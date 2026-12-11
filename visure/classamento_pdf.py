import logging
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Sequence

import pdfplumber

from .classamento_workbook import Parcel, normalize_cell_text, positive_id

logger = logging.getLogger(__name__)

_LAND_HEADER = re.compile(
    r"Comune di (.+?)\s*\((?:Codice\s*:\s*)?([A-Z][0-9]{3})\)(?:\s*\(SA\))?"
    r"\s+(?:Provincia di SALERNO\s+)?Catasto Terreni\s+"
    r"Foglio\s*:?\s*([0-9]+)\s+Particella\s*:?\s*([0-9]+)\b",
    re.IGNORECASE,
)
_PARCEL_SECTION = re.compile(
    r"Unità immobiliare (?:dal\s+[0-9]{2}/[0-9]{2}/[0-9]{4}|dall[’']impianto meccanografico)",
    re.IGNORECASE,
)


class ClassamentoPdfError(ValueError):
    """A downloaded cadastral PDF could not be verified and read."""


@dataclass(frozen=True)
class ClassamentoResult:
    parcel: Parcel
    number: int
    sub: str | None
    portion: str | None
    quality: str
    class_number: int | None
    area_sq_m: int
    deductions: str | None
    land_income: Decimal | None
    agricultural_income: Decimal | None
    source_details: str | None


def _read_income(value: str) -> Decimal | None:
    if value in ("", "-"):
        return None
    match = re.search(r"\bEuro\s*([0-9.]+,[0-9]{2})\b", value, re.IGNORECASE)
    if match is None:
        raise ClassamentoPdfError("A PDF income amount could not be read.")
    return Decimal(match[1].replace(".", "").replace(",", "."))


def _read_area(value: str) -> int:
    parts = value.split()
    if not 1 <= len(parts) <= 3 or any(re.fullmatch(r"[0-9]+", part) is None for part in parts):
        raise ClassamentoPdfError("The PDF area could not be read.")
    hectares, ares, centiares = map(int, ["0"] * (3 - len(parts)) + parts)
    if ares > 99 or centiares > 99:
        raise ClassamentoPdfError("The PDF area has ambiguous units.")
    return hectares * 10_000 + ares * 100 + centiares


def _make_result(table: Sequence[Sequence[str | None]], parcel: Parcel) -> ClassamentoResult:
    if len(table) < 4:
        raise ClassamentoPdfError("The Classamento table is incomplete.")
    sections, identity, income = table[:3]
    matches = [row for row in table[3:] if row and normalize_cell_text(row[0]).isascii()
               and normalize_cell_text(row[0]).isdigit()]
    if len(matches) != 1:
        raise ClassamentoPdfError("The Classamento PDF must contain one unambiguous parcel row.")
    row = matches[0]

    def field(headers: Sequence[str | None], name: str) -> str:
        columns = [
            index for index, cell in enumerate(headers)
            if normalize_cell_text(cell).casefold() == name.casefold()
        ]
        if len(columns) != 1 or columns[0] >= len(row):
            raise ClassamentoPdfError(f"The Classamento table field '{name}' is missing or ambiguous.")
        return normalize_cell_text(row[columns[0]])

    try:
        table_ids = positive_id(field(identity, "Foglio")), positive_id(field(identity, "Particella"))
        number = positive_id(field(sections, "N."))
    except ClassamentoPdfError:
        raise
    except ValueError as error:
        raise ClassamentoPdfError("The Classamento table has an invalid numeric identifier.") from error
    if table_ids != (parcel.foglio, parcel.particella):
        raise ClassamentoPdfError("The Classamento table identifiers do not match the queued parcel.")

    quality = field(identity, "Qualità Classe")
    numbers = list(re.finditer(r"(?<!\S)[0-9]+(?!\S)", quality))
    if len(numbers) > 1:
        raise ClassamentoPdfError("The PDF quality and class fields are ambiguous.")
    class_number = None
    if numbers:
        match = numbers[0]
        class_number = int(match[0])
        quality = normalize_cell_text(f"{quality[:match.start()]} {quality[match.end():]}")

    return ClassamentoResult(
        parcel=parcel,
        number=number,
        sub=field(identity, "Sub") or None,
        portion=field(identity, "Porz") or None,
        quality=quality,
        class_number=class_number,
        area_sq_m=_read_area(field(income, "ha are ca")),
        deductions=field(identity, "Deduz") or None,
        land_income=_read_income(field(income, "Dominicale")),
        agricultural_income=_read_income(field(income, "Agrario")),
        source_details=field(sections, "DATI DERIVANTI DA") or None,
    )


def read_classamento_pdf(path: Path, parcel: Parcel) -> ClassamentoResult:
    logger.info("step=10 phase=classamento_pdf action=extract")
    try:
        with pdfplumber.open(path) as pdf:
            if not pdf.pages:
                raise ClassamentoPdfError("The PDF has no pages.")
            if header := _LAND_HEADER.search(normalize_cell_text(pdf.pages[0].extract_text())):
                comune, code, foglio, particella = header.groups()
                observed = (normalize_cell_text(comune).upper(), code.upper(), int(foglio), int(particella))
            else:
                raise ClassamentoPdfError("The PDF has no recognized Catasto Terreni heading.")
            if observed != (parcel.comune, parcel.codice, parcel.foglio, parcel.particella):
                raise ClassamentoPdfError("The PDF heading does not match the queued parcel.")
            logger.info("step=10 phase=classamento_pdf check=parcel_header matched=true")

            candidates = []
            for page in pdf.pages:
                for table in page.find_tables():
                    left, top, right, _ = table.bbox
                    if top <= page.bbox[1]:
                        continue
                    above = page.crop((left, max(page.bbox[1], top - 25), right, top)).extract_text()
                    lines = [text for line in (above or "").splitlines() if (text := normalize_cell_text(line))]
                    if not lines or _PARCEL_SECTION.fullmatch(lines[-1]) is None:
                        continue
                    grid = table.extract()
                    if grid and any(normalize_cell_text(cell) == "DATI CLASSAMENTO" for cell in grid[0]):
                        candidates.append(grid)
            if len(candidates) != 1:
                raise ClassamentoPdfError("The PDF must contain exactly one primary Classamento table.")

            result = _make_result(candidates[0], parcel)
            logger.info("step=10 phase=classamento_pdf check=parcel_table matched=true")
            return result
    except ClassamentoPdfError:
        raise
    except Exception as error:
        logger.warning("step=10 phase=classamento_pdf outcome=unreadable error_type=%s", type(error).__name__)
        raise ClassamentoPdfError("The downloaded PDF could not be read.") from error

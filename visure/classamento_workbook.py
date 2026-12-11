import logging
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Mapping
from unicodedata import normalize

from openpyxl import load_workbook
from openpyxl.cell import Cell
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.worksheet import Worksheet

if TYPE_CHECKING:
    from .classamento_pdf import ClassamentoResult

logger = logging.getLogger(__name__)

ELIGIBLE_OUTCOME = "Corrispondenza numerica preliminare"
PROVINCE = "SALERNO"
MUNICIPALITY_CODES = {
    "BUCCINO": "B242",
    "CONTURSI TERME": "C974",
    "PALOMONTE": "G292",
    "SICIGNANO DEGLI ALBURNI": "M253",
    "OLIVETO CITRA": "G039",
    "POSTIGLIONE": "G939",
}
_INPUT_COLUMNS = ("Comune", "Foglio", "Particella", "Esito")
_RESULT_COLUMNS = (
    ("N. visura", "number", 12),
    ("Sub", "sub", 8),
    ("Porz.", "portion", 8),
    ("Qualità", "quality", 22),
    ("Classe", "class_number", 8),
    ("Superficie (m²)", "area_sq_m", 17),
    ("Deduz.", "deductions", 11),
    ("Reddito dominicale (EUR)", "land_income", 25),
    ("Reddito agrario (EUR)", "agricultural_income", 23),
    ("Dati derivanti da", "source_details", 68),
)


class ClassamentoWorkbookError(ValueError):
    """An input or output workbook failed validation."""


@dataclass(frozen=True)
class Parcel:
    comune: str
    codice: str
    foglio: int
    particella: int


@dataclass(frozen=True)
class ClassamentoWorkbook:
    source: Path
    worksheet_name: str
    parcels: tuple[Parcel, ...]
    eligible_rows: int
    parcel_rows: tuple[tuple[int, Parcel], ...]


def normalize_cell_text(value: object) -> str:
    return " ".join(normalize("NFC", "" if value is None else str(value)).split())


def positive_id(value: object) -> int:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = normalize_cell_text(value)
    if re.fullmatch(r"[0-9]+", text) is None or int(text) == 0:
        raise ValueError("Expected a positive whole number")
    return int(text)


def _column_indices(headers: tuple[object, ...], name: str) -> list[int]:
    return [
        index for index, value in enumerate(headers)
        if normalize_cell_text(value).casefold() == name.casefold()
    ]


def _read_parcel_rows(source: Path) -> tuple[str, tuple[tuple[int, Parcel], ...]]:
    logger.info("step=0 phase=classamento_workbook action=read_xlsx")
    try:
        book = load_workbook(source, read_only=True, data_only=True)
    except Exception as error:
        logger.warning("step=0 phase=classamento_workbook check=read_xlsx matched=false error_type=%s",
                       type(error).__name__)
        raise ClassamentoWorkbookError("The Excel workbook could not be read.") from error
    try:
        matching_sheets = []
        for sheet in book.worksheets:
            headers = next(sheet.values, ())
            matches = [_column_indices(headers, name) for name in _INPUT_COLUMNS]
            if all(len(matches_for_column) == 1 for matches_for_column in matches):
                matching_sheets.append((sheet.title, tuple(match[0] for match in matches)))
        if not matching_sheets:
            raise ClassamentoWorkbookError(
                "No worksheet has one of each required column in its first row (Comune, Foglio, Particella, Esito)."
            )
        if len(matching_sheets) > 1:
            raise ClassamentoWorkbookError("Multiple worksheets have the required columns. Keep one matching sheet.")

        worksheet_name, columns = matching_sheets[0]
        rows = book[worksheet_name].iter_rows(min_row=2, values_only=True)
        eligible_rows = []
        for row_number, row in enumerate(rows, start=2):
            comune, foglio, particella, outcome = (row[index] if index < len(row) else None for index in columns)
            if normalize_cell_text(outcome) != ELIGIBLE_OUTCOME:
                continue
            comune = normalize_cell_text(comune).upper()
            code = MUNICIPALITY_CODES.get(comune)
            if code is None:
                raise ClassamentoWorkbookError(f"Row {row_number} has an unsupported Salerno municipality.")
            try:
                parcel = Parcel(comune, code, positive_id(foglio), positive_id(particella))
            except ValueError as error:
                raise ClassamentoWorkbookError(
                    f"Row {row_number} must have positive whole numbers for Foglio and Particella."
                ) from error
            eligible_rows.append((row_number, parcel))

        if not eligible_rows:
            raise ClassamentoWorkbookError(f"No rows have Esito '{ELIGIBLE_OUTCOME}'.")
        return worksheet_name, tuple(eligible_rows)
    finally:
        book.close()


def read_classamento_workbook(source: Path) -> ClassamentoWorkbook:
    if source.suffix.casefold() != ".xlsx":
        raise ClassamentoWorkbookError("Choose an Excel workbook with the .xlsx extension.")
    source = source.resolve()
    worksheet_name, rows = _read_parcel_rows(source)
    parcels = tuple(dict.fromkeys(parcel for _, parcel in rows))
    logger.info("step=0 phase=classamento_workbook outcome=validated eligible_rows=%d unique_jobs=%d",
                len(rows), len(parcels))
    return ClassamentoWorkbook(source, worksheet_name, parcels, len(rows), rows)


def _headers(sheet: Worksheet) -> tuple[object, ...]:
    return tuple(cell.value for cell in sheet[1])


def _move_province_to_front(sheet: Worksheet) -> None:
    columns = _column_indices(_headers(sheet), "Provincia")
    if len(columns) > 1:
        raise ClassamentoWorkbookError("The 'Provincia' column is duplicated.")
    if columns == [0]:
        return

    old_column = columns[0] + 1 if columns else None
    if old_column is None:
        sheet.insert_cols(1)
        sheet.cell(1, 1, "Provincia")._style = sheet.cell(1, 2)._style
        if sheet.auto_filter.ref:
            area = CellRange(sheet.auto_filter.ref)
            area.shift(col_shift=1)
            sheet.auto_filter.ref = area.coord
    else:
        province_cells = [
            (cell.value, cell.data_type, cell._style, cell.comment, cell.hyperlink)
            for (cell,) in sheet.iter_rows(min_col=old_column, max_col=old_column)
        ]
        last_letter = get_column_letter(old_column - 1)
        sheet.move_range(f"A1:{last_letter}{sheet.max_row}", cols=1)
        for row, (value, data_type, style, comment, hyperlink) in enumerate(province_cells, start=1):
            cell = sheet.cell(row, 1)
            cell.hyperlink = hyperlink
            cell.comment = comment
            cell.value, cell.data_type, cell._style = value, data_type, style

    dimensions = list(sheet.column_dimensions.items())
    sheet.column_dimensions.clear()
    for label, dimension in dimensions:
        position = column_index_from_string(label)
        if position == old_column:
            shift = 1 - position
        else:
            shift = int(old_column is None or position < old_column)
        dimension.index = get_column_letter(position + shift)
        if dimension.min is not None:
            dimension.min += shift
        if dimension.max is not None:
            dimension.max += shift
        sheet.column_dimensions[dimension.index] = dimension
    if "A" not in sheet.column_dimensions:
        sheet.column_dimensions["A"].width = 14


def _result_columns(sheet: Worksheet) -> dict[int, str]:
    headers = _headers(sheet)
    last_source_column = len(headers)
    output = {}
    for name, attribute, width in _RESULT_COLUMNS:
        matches = _column_indices(headers, name)
        if len(matches) > 1:
            raise ClassamentoWorkbookError(f"The '{name}' output column is duplicated.")
        if matches:
            column = matches[0] + 1
        else:
            column = sheet.max_column + 1
            sheet.cell(1, column, name)._style = sheet.cell(1, last_source_column)._style
            sheet.column_dimensions[get_column_letter(column)].width = width
        output[column] = attribute
    return output


def _write_text_as_value(cell: Cell, value: object) -> None:
    cell.value = value
    if isinstance(value, str) and cell.data_type in {"f", "e"}:
        cell.data_type = "s"


def write_classamento_workbook(
    workbook: ClassamentoWorkbook,
    results: Mapping[Parcel, "ClassamentoResult"],
    destination: Path,
) -> None:
    if destination.suffix.casefold() != ".xlsx":
        raise ClassamentoWorkbookError("The output workbook must use the .xlsx extension.")
    if destination.resolve() == workbook.source or (
        destination.exists() and destination.samefile(workbook.source)
    ):
        raise ClassamentoWorkbookError("Choose an output workbook different from the source.")
    if any(parcel not in workbook.parcels or result.parcel != parcel for parcel, result in results.items()):
        raise ClassamentoWorkbookError("A PDF result does not match the queued parcel.")
    if _read_parcel_rows(workbook.source) != (workbook.worksheet_name, workbook.parcel_rows):
        raise ClassamentoWorkbookError("The source workbook changed after the queue was validated.")

    logger.info("step=10 phase=classamento_workbook action=write_xlsx completed_jobs=%d", len(results))
    book = load_workbook(workbook.source)
    temporary_path = None
    try:
        sheet = book[workbook.worksheet_name]
        _move_province_to_front(sheet)
        last_source_column = sheet.max_column
        result_columns = _result_columns(sheet)
        for row, parcel in workbook.parcel_rows:
            result = results.get(parcel)
            if result is None:
                continue
            province = sheet.cell(row, 1)
            if not province.has_style:
                province._style = sheet.cell(row, 2)._style
            _write_text_as_value(province, PROVINCE)
            for column, attribute in result_columns.items():
                cell = sheet.cell(row, column)
                if column > last_source_column:
                    cell._style = sheet.cell(row, last_source_column)._style
                _write_text_as_value(cell, getattr(result, attribute))
                if attribute in {"land_income", "agricultural_income"}:
                    cell.number_format = "0.00"

        with NamedTemporaryFile(dir=destination.parent, suffix=".xlsx", delete=False) as temporary:
            temporary_path = Path(temporary.name)
        book.save(temporary_path)
        temporary_path.replace(destination)
        logger.info("step=10 phase=classamento_workbook outcome=saved")
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        book.close()

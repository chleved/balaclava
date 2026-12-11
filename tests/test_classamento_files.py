import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from openpyxl import Workbook, load_workbook

from visure.classamento_pdf import ClassamentoPdfError, ClassamentoResult, read_classamento_pdf
from visure.classamento_workbook import (
    ELIGIBLE_OUTCOME,
    ClassamentoWorkbookError,
    Parcel,
    read_classamento_workbook,
    write_classamento_workbook,
)

BUCCINO = Parcel("BUCCINO", "B242", 3, 24)
PALOMONTE = Parcel("PALOMONTE", "G292", 5, 7)
_WORKSHEET_NAME = "Salerno July"
_HEADERS = ("Comune", "Foglio", "Particella", "Esito")
_PDF_HEADER = "Comune di BUCCINO (Codice: B242) (SA) Catasto Terreni Foglio: 003 Particella: 24"
_TABLE = [
    ["N.", "DATI CLASSAMENTO", None, None, None, None, None, None, None, None, "DATI DERIVANTI DA"],
    [None, "Foglio", "Particella", "Sub", "Porz", "Qualità Classe", None, "Deduz", None, None, None],
    [None, None, None, None, None, None, "ha are ca", None, "Dominicale", "Agrario", None],
    ["1", "3", "24", "", "AA", "SEMINATIVO 2", "1 02 03", "", "Euro 2,35", "-", "=dato test"],
]


class ClassamentoWorkbookTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def _source(self, *, rows=(), headers=_HEADERS, sheet_name=_WORKSHEET_NAME):
        source = self.root / "source.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = sheet_name
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        book.create_sheet("Other")["A1"] = "untouched"
        book.save(source)
        book.close()
        return source

    def test_reads_unique_jobs_in_source_order_and_keeps_duplicate_row_numbers(self) -> None:
        source = self._source(rows=[
            (" buccino ", "003", "24", ELIGIBLE_OUTCOME),
            ("unsupported", 0, None, "Skipped"),
            ("PALOMONTE", 5, 7, ELIGIBLE_OUTCOME),
            ("BUCCINO", 3, 24, ELIGIBLE_OUTCOME),
        ])
        workbook = read_classamento_workbook(source)
        self.assertEqual(workbook.worksheet_name, _WORKSHEET_NAME)
        self.assertEqual(workbook.parcels, (BUCCINO, PALOMONTE))
        self.assertEqual(workbook.eligible_rows, 3)
        self.assertEqual(workbook.parcel_rows, ((2, BUCCINO), (4, PALOMONTE), (5, BUCCINO)))

    def test_validates_sheet_fields_and_eligible_numeric_values(self) -> None:
        for headers, rows, error in (
            (("Comune", "Foglio", "Esito"), [], "No worksheet.*Particella"),
            ((*_HEADERS, "Comune"), [], "No worksheet.*Comune"),
            (_HEADERS, [], "No rows"),
            (_HEADERS, [("BUCCINO", 0, 3, ELIGIBLE_OUTCOME)], "Row 2.*positive whole"),
            (_HEADERS, [("BOLOGNA", 1, 3, ELIGIBLE_OUTCOME)], "Row 2.*unsupported"),
        ):
            with self.subTest(error=error):
                source = self._source(rows=rows, headers=headers)
                with self.assertRaisesRegex(ClassamentoWorkbookError, error):
                    read_classamento_workbook(source)

    def test_selects_the_tab_by_headers_even_when_another_tab_is_active(self) -> None:
        source = self._source(
            headers=("esito", " Particella ", "FOGLIO", "Comune"),
            rows=[(ELIGIBLE_OUTCOME, 24, 3, "BUCCINO")],
            sheet_name="Parcels to verify",
        )
        book = load_workbook(source)
        book.active = 1
        book.save(source)
        book.close()

        workbook = read_classamento_workbook(source)
        self.assertEqual(workbook.worksheet_name, "Parcels to verify")
        self.assertEqual(workbook.parcels, (BUCCINO,))

    def test_rejects_multiple_tabs_with_the_required_columns(self) -> None:
        source = self._source(rows=[("BUCCINO", 3, 24, ELIGIBLE_OUTCOME)])
        book = load_workbook(source)
        book.create_sheet("Another parcel list").append(_HEADERS)
        book.save(source)
        book.close()

        with self.assertRaisesRegex(ClassamentoWorkbookError, "Multiple worksheets"):
            read_classamento_workbook(source)

    def test_export_fills_duplicate_rows_and_preserves_input(self) -> None:
        source = self._source(
            headers=("Comune", "Provincia", "Foglio", "Particella", "Esito", "Qualità"),
            rows=[
                ("BUCCINO", None, "003", 24, ELIGIBLE_OUTCOME, "Old"),
                ("BUCCINO", "SA", 3, 24, ELIGIBLE_OUTCOME, None),
                ("BUCCINO", "SA", 3, 24, "Skipped", "Keep"),
            ],
        )
        original_bytes = source.read_bytes()
        workbook = read_classamento_workbook(source)
        result = ClassamentoResult(
            BUCCINO, 1, None, "AA", "SEMINATIVO", 2, 10203, None, Decimal("2.35"), None, "=dato test"
        )
        output = self.root / "result.xlsx"

        write_classamento_workbook(workbook, {BUCCINO: result}, output)

        self.assertEqual(source.read_bytes(), original_bytes)
        book = load_workbook(output)
        try:
            sheet = book[_WORKSHEET_NAME]
            columns = {cell.value: cell.column for cell in sheet[1]}
            self.assertEqual(sheet["A1"].value, "Provincia")
            self.assertEqual(sum(cell.value == "Qualità" for cell in sheet[1]), 1)
            self.assertEqual(sheet.cell(2, columns["Foglio"]).value, "003")
            for row in (2, 3):
                self.assertEqual(sheet.cell(row, 1).value, "SALERNO")
                self.assertEqual(sheet.cell(row, columns["Qualità"]).value, "SEMINATIVO")
                self.assertEqual(sheet.cell(row, columns["Superficie (m²)"]).value, 10203)
                income = sheet.cell(row, columns["Reddito dominicale (EUR)"])
                self.assertEqual(income.value, 2.35)
                self.assertEqual(income.number_format, "0.00")
                details = sheet.cell(row, columns["Dati derivanti da"])
                self.assertEqual(details.value, "=dato test")
                self.assertEqual(details.data_type, "s")
            self.assertEqual(sheet.cell(4, 1).value, "SA")
            self.assertEqual(sheet.cell(4, columns["Qualità"]).value, "Keep")
            self.assertEqual(book["Other"]["A1"].value, "untouched")
        finally:
            book.close()

    def test_export_rejects_source_output_and_changed_queue(self) -> None:
        source = self._source(rows=[("BUCCINO", 3, 24, ELIGIBLE_OUTCOME)])
        workbook = read_classamento_workbook(source)
        with self.assertRaisesRegex(ClassamentoWorkbookError, "different from the source"):
            write_classamento_workbook(workbook, {}, source)
        self._source(rows=[("PALOMONTE", 5, 7, ELIGIBLE_OUTCOME)])
        with self.assertRaisesRegex(ClassamentoWorkbookError, "source workbook changed"):
            write_classamento_workbook(workbook, {}, self.root / "result.xlsx")
        self._source(rows=[("BUCCINO", 3, 24, ELIGIBLE_OUTCOME)], sheet_name="Renamed")
        with self.assertRaisesRegex(ClassamentoWorkbookError, "source workbook changed"):
            write_classamento_workbook(workbook, {}, self.root / "result.xlsx")


class ClassamentoPdfTests(unittest.TestCase):
    def _pdf(self, *, header: str = _PDF_HEADER, table=_TABLE, duplicate_table: bool = False):
        page = MagicMock()
        page.bbox = (0, 0, 100, 100)
        page.extract_text.return_value = header
        page.crop.return_value.extract_text.return_value = "Unità immobiliare dall’impianto meccanografico"
        candidate = MagicMock()
        candidate.bbox = (5, 30, 95, 80)
        candidate.extract.return_value = table
        page.find_tables.return_value = [candidate, candidate] if duplicate_table else [candidate]
        context = MagicMock()
        context.__enter__.return_value.pages = [page]
        return context, page

    def test_verifies_and_extracts_classamento_values(self) -> None:
        context, _ = self._pdf()
        with patch("visure.classamento_pdf.pdfplumber.open", return_value=context):
            result = read_classamento_pdf(Path("test.pdf"), BUCCINO)
        self.assertEqual(result.parcel, BUCCINO)
        self.assertEqual(result.class_number, 2)
        self.assertEqual(result.quality, "SEMINATIVO")
        self.assertEqual(result.area_sq_m, 10203)
        self.assertEqual(result.land_income, Decimal("2.35"))
        self.assertIsNone(result.agricultural_income)

    def test_refuses_foreign_parcel_before_scanning_tables(self) -> None:
        context, page = self._pdf()
        with patch("visure.classamento_pdf.pdfplumber.open", return_value=context):
            with self.assertRaisesRegex(ClassamentoPdfError, "heading does not match"):
                read_classamento_pdf(Path("test.pdf"), PALOMONTE)
        page.find_tables.assert_not_called()

    def test_refuses_mismatched_table_or_ambiguous_document(self) -> None:
        table = [list(row) for row in _TABLE]
        table[3][2] = "25"
        for settings, error in (
            ({"table": table}, "table identifiers do not match"),
            ({"duplicate_table": True}, "exactly one primary"),
        ):
            with self.subTest(error=error):
                context, _ = self._pdf(**settings)
                with patch("visure.classamento_pdf.pdfplumber.open", return_value=context):
                    with self.assertRaisesRegex(ClassamentoPdfError, error):
                        read_classamento_pdf(Path("test.pdf"), BUCCINO)

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from visure.classamento_workbook import ClassamentoWorkbook, Parcel
from visure.playwright_mcp import PlaywrightConnectionError
from visure.salerno_batch import SalernoBatch, run_salerno_batch
from visure.salerno_job import prepare_salerno_job
from visure.sister import SALERNO_RETURN_URL, VISURA_READY_URL, SisterCheckError, SisterState


class SalernoBatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.parcel = Parcel("BUCCINO", "B242", 3, 24)
        workbook = ClassamentoWorkbook(root / "input.xlsx", "Parcels", (self.parcel,), 1, ((2, self.parcel),))
        self.batch = SalernoBatch(workbook, root / "output.xlsx")

    async def test_download_failure_persists_request_without_resubmitting_on_retry(self) -> None:
        browser = AsyncMock()
        progress = Mock()
        with (
            patch("visure.salerno_batch.prepare_salerno_job", return_value=SisterState.READY),
            patch("visure.salerno_batch.submit_salerno_entry") as fill,
            patch("visure.salerno_batch.prepare_visura_preview"),
            patch("visure.salerno_batch.submit_visura_request", return_value="91") as submit,
            patch(
                "visure.salerno_batch.download_visura_pdf",
                side_effect=PlaywrightConnectionError("File-only download pending"),
            ) as download,
        ):
            for _ in range(2):
                with self.assertRaisesRegex(PlaywrightConnectionError, "File-only"):
                    await run_salerno_batch(browser, self.batch, progress)

        fill.assert_awaited_once()
        submit.assert_awaited_once()
        self.assertEqual(download.await_count, 2)
        self.assertEqual((self.batch.pdf_folder / "B242-3-24.request").read_text(), "91")

    async def test_uncertain_previous_inoltra_stops_before_touching_chrome(self) -> None:
        self.batch.pdf_folder.mkdir()
        (self.batch.pdf_folder / "B242-3-24.request").touch()
        browser = AsyncMock()

        with self.assertRaisesRegex(SisterCheckError, "previous submission is uncertain"):
            await run_salerno_batch(browser, self.batch, Mock())

        self.assertEqual(browser.mock_calls, [])

    async def test_saved_pdf_rebuilds_excel_without_a_browser_request(self) -> None:
        self.batch.pdf_folder.mkdir()
        (self.batch.pdf_folder / "B242-3-24.request").write_text("91")
        pdf = self.batch.pdf_folder / "DOC_91.pdf"
        pdf.touch()
        browser = AsyncMock()
        parsed_result = object()
        with (
            patch("visure.salerno_batch.read_classamento_pdf", return_value=parsed_result) as read,
            patch("visure.salerno_batch.write_classamento_workbook") as write,
        ):
            self.assertEqual(await run_salerno_batch(browser, self.batch, Mock()), 1)

        read.assert_called_once_with(pdf, self.parcel)
        write.assert_called_once_with(self.batch.workbook, {self.parcel: parsed_result}, self.batch.destination)
        self.assertEqual(browser.mock_calls, [])

    async def test_next_job_can_return_from_its_previous_verified_request(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = f"{VISURA_READY_URL}?idRichiesta=91"
        browser.navigate.return_value = SALERNO_RETURN_URL

        self.assertIs(await prepare_salerno_job(browser, {"91"}), SisterState.READY)
        browser.navigate.assert_awaited_once_with(SALERNO_RETURN_URL)

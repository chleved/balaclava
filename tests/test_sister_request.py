import unittest
from pathlib import Path
from unittest.mock import ANY, AsyncMock, call, patch

from visure.classamento_workbook import Parcel
from visure.sister import VISURA_PREVIEW_URL, VISURA_READY_URL, VISURA_SUBMIT_URL, SisterCheckError
from visure.sister_request import (
    download_visura_pdf,
    prepare_visura_preview,
    ready_request_id,
    submit_visura_request,
)


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_runs_placeholder_before_selecting_sintetica(self) -> None:
        parcel = Parcel("BUCCINO", "B242", 3, 24)
        browser = AsyncMock()
        browser.current_url.return_value = VISURA_PREVIEW_URL
        browser.visible_text.return_value = False

        def verify_identity(entry: Parcel) -> bool:
            self.assertEqual(entry, parcel)
            self.assertEqual(browser.mock_calls, [call.current_url()])
            return True

        with patch("visure.sister_request._preview_matches_parcel", side_effect=verify_identity):
            await prepare_visura_preview(browser, parcel)

        self.assertEqual(browser.mock_calls, [
            call.current_url(), call.select_synthetic_pdf(), call.visible_text(ANY),
        ])

    async def test_unexpected_preview_stops_before_selecting_a_radio(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = VISURA_READY_URL

        with self.assertRaisesRegex(SisterCheckError, "expected Sister preview"):
            await prepare_visura_preview(browser, Parcel("BUCCINO", "B242", 3, 24))

        self.assertEqual(browser.mock_calls, [call.current_url()])

    async def test_security_code_requires_manual_intervention(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = VISURA_PREVIEW_URL
        browser.visible_text.return_value = True

        with self.assertRaisesRegex(SisterCheckError, "requires a security code"):
            await prepare_visura_preview(browser, Parcel("BUCCINO", "B242", 3, 24))

        browser.select_synthetic_pdf.assert_awaited_once_with()
        self.assertRegex("Codice di sicurezza", browser.visible_text.await_args.args[0])
        browser.click_control_if_visible.assert_not_awaited()


class RequestTests(unittest.IsolatedAsyncioTestCase):
    def test_request_id_requires_the_sister_ready_page_and_one_ascii_numeric_id(self) -> None:
        self.assertEqual(ready_request_id(f"{VISURA_READY_URL}?idRichiesta=123"), "123")
        for url in (
            VISURA_READY_URL,
            f"{VISURA_READY_URL}?idRichiesta=",
            f"{VISURA_READY_URL}?idRichiesta=abc",
            f"{VISURA_READY_URL}?idRichiesta=%D9%A1",
            f"{VISURA_READY_URL}?idRichiesta=123&idRichiesta=456",
            f"{VISURA_PREVIEW_URL}?idRichiesta=123",
            f"{VISURA_READY_URL.replace('.gov.it', '.gov.it.example.org')}?idRichiesta=123",
        ):
            with self.subTest(url=url):
                self.assertIsNone(ready_request_id(url))

    async def test_inoltra_click_waits_for_the_ready_page_without_resubmitting(self) -> None:
        browser = AsyncMock()
        browser.click_control_if_visible.return_value = True
        browser.current_url.side_effect = [VISURA_SUBMIT_URL, f"{VISURA_READY_URL}?idRichiesta=123"]

        with patch("visure.sister_request.asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertEqual(await submit_visura_request(browser), "123")

        sleep.assert_awaited_once()
        self.assertEqual(browser.mock_calls, [
            call.click_control_if_visible("Inoltra"), call.current_url(), call.current_url(),
        ])

    async def test_missing_inoltra_stops_without_a_page_check(self) -> None:
        browser = AsyncMock()
        browser.click_control_if_visible.return_value = False

        with self.assertRaisesRegex(SisterCheckError, "Inoltra button was missing"):
            await submit_visura_request(browser)

        self.assertEqual(browser.mock_calls, [call.click_control_if_visible("Inoltra")])

    async def test_unverified_submission_stops_without_resubmitting(self) -> None:
        browser = AsyncMock()
        browser.click_control_if_visible.return_value = True
        browser.current_url.return_value = VISURA_READY_URL

        with self.assertRaisesRegex(SisterCheckError, "Check Richieste before retrying"):
            await submit_visura_request(browser)

        browser.click_control_if_visible.assert_awaited_once_with("Inoltra")

    async def test_download_uses_the_matching_request_and_ready_notice(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = f"{VISURA_READY_URL}?idRichiesta=123"
        browser.visible_text.return_value = True
        destination = Path("DOC_123.pdf")

        await download_visura_pdf(browser, "123", destination)

        self.assertEqual(browser.mock_calls, [
            call.current_url(), call.visible_text(ANY), call.save_sister_pdf("123", destination),
        ])
        notice = browser.visible_text.await_args.args[0]
        self.assertRegex("Il documento richiesto è pronto", notice)
        self.assertNotRegex("Il documento richiesto non è pronto", notice)

    async def test_download_stops_for_another_request_or_a_missing_notice(self) -> None:
        for current_id in ("123", "456"):
            with self.subTest(current_id=current_id):
                browser = AsyncMock()
                browser.current_url.return_value = f"{VISURA_READY_URL}?idRichiesta={current_id}"
                browser.visible_text.return_value = False

                with self.assertRaisesRegex(SisterCheckError, "expected PDF as ready"):
                    await download_visura_pdf(browser, "123", Path("DOC_123.pdf"))

                browser.save_sister_pdf.assert_not_awaited()
                if current_id != "123":
                    browser.visible_text.assert_not_awaited()

import unittest
from unittest.mock import AsyncMock, call

from visure.sister import (
    OPEN_SISTER_URL,
    PRIVACY_URL,
    SISTER_SERVICES_URL,
    VISURE_URL,
    SisterCheckError,
    SisterState,
    reach_visure,
)


class SisterTests(unittest.IsolatedAsyncioTestCase):
    async def test_optional_conferma_opens_privacy_before_visure(self) -> None:
        browser = AsyncMock()
        browser.navigate.side_effect = [SISTER_SERVICES_URL, VISURE_URL]
        browser.click_control_if_visible.return_value = True
        browser.current_url.return_value = PRIVACY_URL

        self.assertIs(await reach_visure(browser), SisterState.READY)
        self.assertEqual(browser.mock_calls, [
            call.navigate(OPEN_SISTER_URL), call.click_control_if_visible("Conferma"),
            call.current_url(), call.navigate(VISURE_URL),
        ])

    async def test_missing_conferma_goes_directly_to_visure(self) -> None:
        browser = AsyncMock()
        browser.navigate.side_effect = [SISTER_SERVICES_URL, VISURE_URL.replace("/T/TM/VCVC_", "%2FT%2FTM%2FVCVC_")]
        browser.click_control_if_visible.return_value = False

        self.assertIs(await reach_visure(browser), SisterState.READY)
        self.assertEqual(browser.mock_calls, [
            call.navigate(OPEN_SISTER_URL), call.click_control_if_visible("Conferma"),
            call.navigate(VISURE_URL),
        ])

    async def test_already_on_visure_uses_the_current_page(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = VISURE_URL
        self.assertIs(await reach_visure(browser), SisterState.READY)
        self.assertEqual(browser.mock_calls, [call.navigate(OPEN_SISTER_URL)])

    async def test_wrong_privacy_destination_stops_the_workflow(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = SISTER_SERVICES_URL
        browser.click_control_if_visible.return_value = True
        browser.current_url.return_value = "https://example.org/"
        with self.assertRaisesRegex(SisterCheckError, "Conferma opened an unexpected page"):
            await reach_visure(browser)
        self.assertEqual(browser.navigate.await_count, 1)

    async def test_wrong_sister_host_stops_before_checking_conferma(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = "https://sister3.agenziaentrate.gov.it.example.org/Servizi/"
        with self.assertRaisesRegex(SisterCheckError, "expected Sister page"):
            await reach_visure(browser)
        browser.click_control_if_visible.assert_not_awaited()

    async def test_visure_prompt_expiry_and_failed_navigation_require_manual_action(self) -> None:
        for destination in (
            "https://sister3.agenziaentrate.gov.it/Visure/Prompt.do?token=private-test-value",
            "https://www.geoweb.it/PortaleGeoweb/oops/oopsPage.aspx",
            VISURE_URL.replace("VCVC_", "wrong"),
            ConnectionError("Browser did not confirm the requested page"),
        ):
            with self.subTest(destination=destination):
                browser = AsyncMock()
                browser.navigate.side_effect = [PRIVACY_URL, destination]
                with self.assertLogs("visure.sister") as captured:
                    self.assertIs(await reach_visure(browser), SisterState.MANUAL_ACTION)
                self.assertIn("step=4.1", "\n".join(captured.output))
                self.assertNotIn("private-test-value", "\n".join(captured.output))
                self.assertEqual(browser.mock_calls, [
                    call.navigate(OPEN_SISTER_URL), call.navigate(VISURE_URL),
                ])

import unittest
from unittest.mock import AsyncMock, call, patch

from visure.job_workflow import JobRouteError
from visure.salerno_job import prepare_salerno_job
from visure.sister import (
    ACTIVE_SESSION_LINK_URL,
    ACTIVE_SESSION_URL,
    OPEN_SISTER_URL,
    PRIVACY_URL,
    PROVINCE_SELECTOR,
    REQUEST_DATA_URL,
    SALERNO_RETURN_URL,
    SISTER_SERVICES_URL,
    VISURE_ENTRY_URL,
    VISURE_URL,
    SisterCheckError,
    SisterState,
    apply_provincial_office,
    open_sister_session,
)


class SisterTests(unittest.IsolatedAsyncioTestCase):
    async def test_phase_five_applies_salerno_and_verifies_request_page(self) -> None:
        browser = AsyncMock()
        browser.current_url.side_effect = [PRIVACY_URL, VISURE_URL, REQUEST_DATA_URL]
        browser.navigate.side_effect = [VISURE_URL, SALERNO_RETURN_URL]
        browser.select_labeled_option.return_value = True
        browser.click_control_if_visible.return_value = True

        async def verify_pause_delay(seconds: int) -> None:
            self.assertEqual(seconds, 2)
            browser.navigate.assert_not_awaited()

        with patch("visure.salerno_job.sleep", side_effect=verify_pause_delay) as pause:
            self.assertIs(await prepare_salerno_job(browser), SisterState.READY)
        pause.assert_awaited_once()
        self.assertEqual(browser.mock_calls, [
            call.current_url(), call.navigate(VISURE_ENTRY_URL), call.current_url(),
            call.select_labeled_option("Ufficio provinciale di:", "SALERNO Territorio"),
            call.click_control_if_visible("Applica"), call.current_url(),
            call.navigate(SALERNO_RETURN_URL),
        ])

    async def test_phase_five_does_not_apply_when_office_cannot_be_verified(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = VISURE_URL
        browser.select_labeled_option.return_value = False
        with self.assertRaisesRegex(SisterCheckError, "Could not verify SALERNO"):
            await apply_provincial_office(browser, "SALERNO")
        browser.click_control_if_visible.assert_not_awaited()

    async def test_informativa_can_serve_the_provincial_dropdown_directly(self) -> None:
        browser = AsyncMock()
        browser.current_url.side_effect = [PRIVACY_URL, VISURE_ENTRY_URL, REQUEST_DATA_URL]
        browser.navigate.side_effect = [VISURE_ENTRY_URL, SALERNO_RETURN_URL]
        browser.click_link_if_visible.return_value = False
        browser.visible_selector.return_value = True
        browser.select_labeled_option.return_value = True
        browser.click_control_if_visible.return_value = True

        with patch("visure.salerno_job.sleep"):
            self.assertIs(await prepare_salerno_job(browser), SisterState.READY)

        browser.select_labeled_option.assert_awaited_once_with("Ufficio provinciale di:", "SALERNO Territorio")
        browser.click_control_if_visible.assert_awaited_once_with("Applica")

    async def test_confirmation_link_opens_the_dropdown_before_selecting_salerno(self) -> None:
        browser = AsyncMock()
        browser.current_url.side_effect = [VISURE_ENTRY_URL, VISURE_ENTRY_URL, VISURE_URL, REQUEST_DATA_URL]
        browser.navigate.return_value = SALERNO_RETURN_URL
        browser.click_link_if_visible.return_value = True
        browser.visible_selector.return_value = True
        browser.select_labeled_option.return_value = True
        browser.click_control_if_visible.return_value = True

        self.assertIs(await prepare_salerno_job(browser), SisterState.READY)
        self.assertEqual(browser.mock_calls, [
            call.current_url(), call.current_url(),
            call.click_link_if_visible("Conferma Lettura", VISURE_URL), call.current_url(),
            call.visible_selector(PROVINCE_SELECTOR),
            call.select_labeled_option("Ufficio provinciale di:", "SALERNO Territorio"),
            call.click_control_if_visible("Applica"), call.current_url(),
            call.navigate(SALERNO_RETURN_URL),
        ])

    async def test_confirmation_with_no_dropdown_stops_before_selecting_salerno(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = VISURE_ENTRY_URL
        browser.click_link_if_visible.return_value = True
        browser.visible_selector.return_value = False

        with self.assertRaisesRegex(SisterCheckError, "did not show the provincial dropdown"):
            await apply_provincial_office(browser, "SALERNO")

        browser.click_link_if_visible.assert_awaited_once_with("Conferma Lettura", VISURE_URL)
        browser.select_labeled_option.assert_not_awaited()
        browser.click_control_if_visible.assert_not_awaited()

    async def test_phase_five_checks_start_page_button_and_exact_destination_host(self) -> None:
        cases = (
            (PRIVACY_URL, True, REQUEST_DATA_URL, "not on the Visure"),
            (VISURE_URL, False, REQUEST_DATA_URL, "Applica button was missing"),
            (
                VISURE_URL, True,
                "https://sister3.agenziaentrate.gov.it.example.org/Visure/DataRichiesta.do",
                "expected Sister request page",
            ),
        )
        for start, button, end, message in cases:
            with self.subTest(message=message):
                browser = AsyncMock()
                browser.current_url.side_effect = [start, end]
                browser.select_labeled_option.return_value = True
                browser.click_control_if_visible.return_value = button
                with self.assertRaisesRegex(SisterCheckError, message):
                    await apply_provincial_office(browser, "SALERNO")
                if start != VISURE_URL:
                    browser.select_labeled_option.assert_not_awaited()
                    browser.click_control_if_visible.assert_not_awaited()

    async def test_optional_conferma_stops_at_privacy(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = SISTER_SERVICES_URL
        browser.click_control_if_visible.return_value = True
        browser.current_url.return_value = PRIVACY_URL

        await open_sister_session(browser)
        self.assertEqual(browser.mock_calls, [
            call.navigate(OPEN_SISTER_URL, wait_for_redirect=True), call.click_control_if_visible("Conferma"),
            call.current_url(),
        ])

    async def test_active_session_clicks_accedi_once_and_continues_verification(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = ACTIVE_SESSION_URL
        browser.current_url.side_effect = [SISTER_SERVICES_URL, PRIVACY_URL]
        browser.visible_text.return_value = True
        browser.click_link_if_visible.return_value = True
        browser.click_control_if_visible.return_value = True

        await open_sister_session(browser)

        pattern = browser.visible_text.await_args.args[0]
        self.assertRegex("Risulta una sessione già attiva su questa postazione.", pattern)
        self.assertEqual(browser.mock_calls, [
            call.navigate(OPEN_SISTER_URL, wait_for_redirect=True), call.visible_text(pattern),
            call.click_link_if_visible("Accedi", ACTIVE_SESSION_LINK_URL), call.current_url(),
            call.click_control_if_visible("Conferma"), call.current_url(),
        ])

    async def test_active_session_stops_for_an_unverified_prompt_or_failed_recovery(self) -> None:
        for warning, clicked, message in (
            (False, False, "verify Sister's active-session warning"),
            (True, False, "find Sister's active-session Accedi link"),
            (True, True, "still shows the active-session warning"),
        ):
            with self.subTest(message=message):
                browser = AsyncMock()
                browser.navigate.return_value = ACTIVE_SESSION_URL
                browser.current_url.return_value = ACTIVE_SESSION_URL
                browser.visible_text.return_value = warning
                browser.click_link_if_visible.return_value = clicked

                with self.assertRaisesRegex(SisterCheckError, message):
                    await open_sister_session(browser)

                self.assertEqual(browser.click_link_if_visible.await_count, int(warning))
                self.assertEqual(browser.current_url.await_count, int(clicked))
                browser.click_control_if_visible.assert_not_awaited()

    async def test_active_session_lookalike_host_does_not_trigger_recovery(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = ACTIVE_SESSION_URL.replace(".gov.it", ".gov.it.example.org")

        with self.assertRaisesRegex(SisterCheckError, "expected Sister page"):
            await open_sister_session(browser)

        browser.visible_text.assert_not_awaited()
        browser.click_link_if_visible.assert_not_awaited()

    async def test_missing_conferma_goes_directly_to_privacy(self) -> None:
        browser = AsyncMock()
        browser.navigate.side_effect = [SISTER_SERVICES_URL, PRIVACY_URL]
        browser.click_control_if_visible.return_value = False

        await open_sister_session(browser)
        self.assertEqual(browser.mock_calls, [
            call.navigate(OPEN_SISTER_URL, wait_for_redirect=True), call.click_control_if_visible("Conferma"),
            call.navigate(PRIVACY_URL),
        ])

    async def test_verification_accepts_a_landing_already_past_conferma(self) -> None:
        for destination in (PRIVACY_URL, VISURE_URL.replace("/T/TM/VCVC_", "%2FT%2FTM%2FVCVC_")):
            with self.subTest(destination=destination):
                browser = AsyncMock()
                browser.navigate.return_value = destination
                await open_sister_session(browser)
                self.assertEqual(browser.mock_calls, [call.navigate(OPEN_SISTER_URL, wait_for_redirect=True)])

    async def test_salerno_setup_skips_navigation_when_already_on_service_selection(self) -> None:
        browser = AsyncMock()
        browser.current_url.side_effect = [VISURE_URL, VISURE_URL, REQUEST_DATA_URL]
        browser.select_labeled_option.return_value = True
        browser.click_control_if_visible.return_value = True
        browser.navigate.return_value = SALERNO_RETURN_URL
        self.assertIs(await prepare_salerno_job(browser), SisterState.READY)
        browser.navigate.assert_awaited_once_with(SALERNO_RETURN_URL)

    async def test_same_job_reuses_return_page_without_reselecting_province(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        self.assertIs(await prepare_salerno_job(browser), SisterState.READY)
        self.assertEqual(browser.mock_calls, [call.current_url()])

    async def test_return_page_must_match_the_list_and_office(self) -> None:
        for destination in (
            SALERNO_RETURN_URL.replace("codUfficio=FE", "codUfficio=SA"),
            SALERNO_RETURN_URL.replace("lista=IMM", "lista=ALTRO"),
        ):
            with self.subTest(destination=destination):
                browser = AsyncMock()
                browser.current_url.return_value = destination
                with self.assertRaises(JobRouteError):
                    await prepare_salerno_job(browser)
                self.assertEqual(browser.mock_calls, [call.current_url()])

                browser = AsyncMock()
                browser.current_url.side_effect = [VISURE_URL, VISURE_URL, REQUEST_DATA_URL]
                browser.select_labeled_option.return_value = True
                browser.click_control_if_visible.return_value = True
                browser.navigate.return_value = destination
                with self.assertRaisesRegex(SisterCheckError, "property links page"):
                    await prepare_salerno_job(browser)
                browser.navigate.assert_awaited_once_with(SALERNO_RETURN_URL)

    async def test_salerno_setup_leaves_unidentified_pages_untouched(self) -> None:
        for destination in (SISTER_SERVICES_URL, REQUEST_DATA_URL):
            with self.subTest(destination=destination):
                browser = AsyncMock()
                browser.current_url.return_value = destination
                with self.assertRaises(JobRouteError):
                    await prepare_salerno_job(browser)
                self.assertEqual(browser.mock_calls, [call.current_url()])

    async def test_wrong_privacy_destination_stops_the_workflow(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = SISTER_SERVICES_URL
        browser.click_control_if_visible.return_value = True
        browser.current_url.return_value = "https://example.org/"
        with self.assertRaisesRegex(SisterCheckError, "expected page after Conferma"):
            await open_sister_session(browser)
        self.assertEqual(browser.navigate.await_count, 1)

    async def test_wrong_sister_host_stops_before_checking_conferma(self) -> None:
        browser = AsyncMock()
        browser.navigate.return_value = "https://sister3.agenziaentrate.gov.it.example.org/Servizi/"
        with self.assertRaisesRegex(SisterCheckError, "expected Sister page"):
            await open_sister_session(browser)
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
                browser.current_url.return_value = PRIVACY_URL
                browser.navigate.side_effect = [destination]
                with patch("visure.salerno_job.sleep"), self.assertLogs("visure.sister") as captured:
                    self.assertIs(await prepare_salerno_job(browser), SisterState.MANUAL_ACTION)
                self.assertIn("step=4.1", "\n".join(captured.output))
                self.assertNotIn("private-test-value", "\n".join(captured.output))
                self.assertEqual(browser.mock_calls, [
                    call.current_url(), call.navigate(VISURE_ENTRY_URL),
                ])

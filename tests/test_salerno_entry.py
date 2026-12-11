import unittest
from unittest.mock import ANY, AsyncMock, call

from visure.salerno_job import PLACEHOLDER_ENTRY, SalernoEntry, submit_salerno_entry
from visure.sister import SALERNO_RETURN_URL, VISURE_URL, SisterCheckError


class SalernoEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_placeholder_entry_fills_fields_before_submitting(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.visible_text.return_value = True
        browser.select_labeled_option.return_value = True
        browser.fill_labeled_input.return_value = True
        browser.click_control_if_visible.return_value = True
        await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)
        self.assertEqual(browser.mock_calls, [
            call.current_url(),
            call.visible_text(ANY, selector="h1"),
            call.select_labeled_option("Comune", "BUCCINO"),
            call.fill_labeled_input("Foglio", "3"),
            call.fill_labeled_input("Particella", "24"),
            call.click_control_if_visible("Visura"),
        ])
        pattern = browser.visible_text.await_args.args[0]
        self.assertRegex("Ufficio provinciale di: SALERNO Territorio", pattern)
        self.assertNotRegex("Ufficio provinciale di: FERRARA Territorio", pattern)
        self.assertNotRegex("Ufficio provinciale di: SALERNO Altro", pattern)

    async def test_unmatched_provincial_office_stops_before_touching_the_form(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.visible_text.return_value = False

        with self.assertRaisesRegex(SisterCheckError, "provincial office heading does not match SALERNO"):
            await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)

        browser.select_labeled_option.assert_not_awaited()
        browser.fill_labeled_input.assert_not_awaited()
        browser.click_control_if_visible.assert_not_awaited()

    async def test_unmatched_municipality_stops_without_touching_other_fields(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.visible_text.return_value = True
        browser.select_labeled_option.return_value = False
        entry = SalernoEntry("BUCINO", "3", "24")
        with self.assertRaisesRegex(SisterCheckError, "No exact Comune match for 'BUCINO'"):
            await submit_salerno_entry(browser, entry)
        self.assertEqual(browser.mock_calls, [
            call.current_url(), call.visible_text(ANY, selector="h1"), call.select_labeled_option("Comune", "BUCINO"),
        ])

    async def test_failed_numeric_field_stops_before_submitting(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.visible_text.return_value = True
        browser.select_labeled_option.return_value = True
        browser.fill_labeled_input.side_effect = [True, False]
        with self.assertRaisesRegex(SisterCheckError, "Could not verify the Particella field"):
            await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)
        browser.click_control_if_visible.assert_not_awaited()

    async def test_wrong_page_does_not_touch_the_form(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = VISURE_URL
        with self.assertRaisesRegex(SisterCheckError, "not on the property links page"):
            await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)
        self.assertEqual(browser.mock_calls, [call.current_url()])

    async def test_missing_visura_button_reports_a_failure(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.visible_text.return_value = True
        browser.select_labeled_option.return_value = True
        browser.fill_labeled_input.return_value = True
        browser.click_control_if_visible.return_value = False
        with self.assertRaisesRegex(SisterCheckError, "Visura button was missing"):
            await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)

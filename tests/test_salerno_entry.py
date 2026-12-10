import unittest
from unittest.mock import AsyncMock, call

from visure.salerno_job import PLACEHOLDER_ENTRY, SalernoEntry, submit_salerno_entry
from visure.sister import SALERNO_RETURN_URL, VISURE_URL, SisterCheckError


class SalernoEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_placeholder_entry_fills_fields_before_submitting(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.select_labeled_option.return_value = True
        browser.fill_labeled_input.return_value = True
        browser.click_control_if_visible.return_value = True
        await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)
        self.assertEqual(browser.mock_calls, [
            call.current_url(),
            call.select_labeled_option("Comune", "BUCCINO"),
            call.fill_labeled_input("Foglio", "3"),
            call.fill_labeled_input("Particella", "24"),
            call.click_control_if_visible("Visura"),
        ])

    async def test_unmatched_municipality_stops_without_touching_other_fields(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
        browser.select_labeled_option.return_value = False
        entry = SalernoEntry("BUCINO", "3", "24")
        with self.assertRaisesRegex(SisterCheckError, "No exact Comune match for 'BUCINO'"):
            await submit_salerno_entry(browser, entry)
        self.assertEqual(browser.mock_calls, [
            call.current_url(), call.select_labeled_option("Comune", "BUCINO"),
        ])

    async def test_failed_numeric_field_stops_before_submitting(self) -> None:
        browser = AsyncMock()
        browser.current_url.return_value = SALERNO_RETURN_URL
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
        browser.select_labeled_option.return_value = True
        browser.fill_labeled_input.return_value = True
        browser.click_control_if_visible.return_value = False
        with self.assertRaisesRegex(SisterCheckError, "Visura button was missing"):
            await submit_salerno_entry(browser, PLACEHOLDER_ENTRY)

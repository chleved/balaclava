import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

from visure.browser_diagnostics import BrowserTrace, capture_browser_failure, save_browser_failure
from visure.sister import SISTER_SERVICES_URL


class BrowserFailureReportTest(unittest.TestCase):
    def test_report_contains_only_safe_location_and_screen_checks(self) -> None:
        trace = BrowserTrace(phase="sister_step_5")
        trace.set_navigation_target("https://sister3.agenziaentrate.gov.it/Visure/DataRichiesta.do?token=private")
        trace.action_started("browser_click")
        trace.action_outcome = "failed"
        trace.observe_page("https://www.geoweb.it/private-value?token=private", {
            "applica": True, "visible_dropdowns": 2, "text": "private", "conferma": "private",
        })

        with TemporaryDirectory() as folder:
            save_browser_failure(Path(folder), trace, "PlaywrightConnectionError")
            raw = (Path(folder) / "logs" / "browser-failure.json").read_text(encoding="utf-8")

        report = json.loads(raw)
        self.assertEqual(report["last_observed_page"], "https://www.geoweb.it")
        self.assertEqual(report["last_observed_checks"], {"applica": True, "visible_dropdowns": 2})
        self.assertEqual(
            report["last_navigation_target"], "https://sister3.agenziaentrate.gov.it/Visure/DataRichiesta.do"
        )
        self.assertNotIn("private", raw)

    def test_changes_to_page_invalidate_old_screen_checks(self) -> None:
        trace = BrowserTrace()
        trace.observe_page("https://www.geoweb.it/", {"accedi": True})
        trace.action_started("browser_click")
        self.assertEqual(trace.page_checks, {})
        self.assertEqual(trace.last_observed_page, "https://www.geoweb.it/")

    def test_expiry_requires_https_sister_page_and_confirmed_marker(self) -> None:
        trace = BrowserTrace()
        for url, checks, expected in (
            (SISTER_SERVICES_URL, {"session_expired": True}, True),
            (SISTER_SERVICES_URL, {"session_expired": False, "visible_dialogs": 1}, False),
            ("https://www.geoweb.it/", {"session_expired": True}, False),
            ("https://sister3.agenziaentrate.gov.it.example.org/", {"session_expired": True}, False),
        ):
            with self.subTest(url=url, checks=checks):
                trace.observe_page(url, checks)
                self.assertEqual(trace.sister_session_expired(), expected)

    def test_unavailable_reports_do_not_raise(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "logs").touch()
            with self.assertLogs("visure.browser_diagnostics", level="WARNING") as captured:
                save_browser_failure(root, BrowserTrace(), "TestFailure")
        self.assertIn("outcome=write_failed", "\n".join(captured.output))


class BrowserFailureCaptureTest(unittest.IsolatedAsyncioTestCase):
    async def test_report_links_each_complete_html_capture(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            browser = AsyncMock()
            trace = BrowserTrace(phase="sister_step_5")
            first = "<!DOCTYPE html>\n<html><body>Sessione già attiva</body></html>"
            second = "<html><body>" + "x" * 150_000 + "</body></html>"
            browser.capture_page_html.side_effect = [first, second]
            report_path = root / "logs" / "browser-failure.json"

            await capture_browser_failure(root, trace, "FirstFailure", browser)
            first_report = json.loads(report_path.read_text(encoding="utf-8"))
            await capture_browser_failure(root, trace, "SecondFailure", browser)
            second_report = json.loads(report_path.read_text(encoding="utf-8"))

            self.assertNotEqual(first_report["html_file"], second_report["html_file"])
            self.assertEqual((root / first_report["html_file"]).read_bytes(), first.encode())
            self.assertEqual((root / second_report["html_file"]).read_bytes(), second.encode())
            self.assertNotIn("Sessione", json.dumps(first_report))

    async def test_failed_or_disconnected_capture_still_saves_the_report(self) -> None:
        for disconnected in (False, True):
            with self.subTest(disconnected=disconnected), TemporaryDirectory() as folder:
                root = Path(folder)
                browser = AsyncMock()
                browser.capture_page_html.side_effect = ConnectionError("page unavailable")
                trace = BrowserTrace(phase="sister_step_5", reconnect_on_request=disconnected)
                await capture_browser_failure(root, trace, "SisterCheckError", browser)

                report = json.loads((root / "logs" / "browser-failure.json").read_text(encoding="utf-8"))
                self.assertEqual(report["phase"], "sister_step_5")
                self.assertNotIn("html_file", report)
                self.assertEqual(browser.capture_page_html.await_count, int(not disconnected))

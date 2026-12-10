import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from visure.browser_diagnostics import BrowserTrace, save_browser_failure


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

    def test_unavailable_reports_do_not_raise(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "logs").touch()
            with self.assertLogs("visure.browser_diagnostics", level="WARNING") as captured:
                save_browser_failure(root, BrowserTrace(), "TestFailure")
        self.assertIn("outcome=write_failed", "\n".join(captured.output))

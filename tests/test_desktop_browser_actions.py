import os
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from visure.browser_worker import BrowserAction
from visure.desktop import VisureWindow


class FakeWorker(QObject):
    status = Signal(str)
    completed = Signal(str, bool)

    def __init__(self) -> None:
        super().__init__()
        self.requests = []

    def start(self) -> None:
        self.requests.append(BrowserAction.VERIFY_LOGIN)

    def request(self, action: BrowserAction) -> None:
        self.requests.append(action)


class DesktopBrowserActionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_start_requires_verification_and_runs_a_separate_action(self) -> None:
        worker = FakeWorker()
        with (
            patch("visure.desktop.BrowserWorker", return_value=worker),
            patch.object(VisureWindow, "load_selected_model"),
        ):
            window = VisureWindow(Path("ignored.log"), Path("."))
            self.addCleanup(window.close)
            self.assertFalse(window.scrape_button.isEnabled())
            window.verify_button.click()
            self.assertFalse(window.verify_button.isEnabled())
            self.assertFalse(window.scrape_button.isEnabled())
            self.assertEqual(worker.requests, [BrowserAction.VERIFY_LOGIN])

            worker.completed.emit("Login verified", True)
            self.assertTrue(window.scrape_button.isEnabled())
            window.scrape_button.click()
            self.assertFalse(window.verify_button.isEnabled())
            self.assertFalse(window.scrape_button.isEnabled())
            self.assertEqual(worker.requests, [BrowserAction.VERIFY_LOGIN, BrowserAction.START_JOB])

            worker.completed.emit("Job prepared", False)
            self.assertTrue(window.verify_button.isEnabled())
            self.assertFalse(window.scrape_button.isEnabled())

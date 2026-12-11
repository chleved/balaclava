import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
from openpyxl import Workbook

from visure.browser_worker import BrowserAction
from visure.classamento_workbook import ELIGIBLE_OUTCOME, SHEET_NAME
from visure.desktop import VisureWindow


class FakeWorker(QObject):
    status = Signal(str)
    completed = Signal(str, bool)

    def __init__(self) -> None:
        super().__init__()
        self.requests = []
        self.batch = None

    def start(self) -> None:
        self.requests.append(BrowserAction.VERIFY_LOGIN)

    def request(self, action: BrowserAction, batch=None) -> None:
        self.requests.append(action)
        self.batch = batch


class DesktopBrowserActionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_start_requires_verification_and_runs_a_separate_action(self) -> None:
        worker = FakeWorker()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source = Path(folder.name) / "input.xlsx"
        destination = Path(folder.name) / "result.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = SHEET_NAME
        sheet.append(("Comune", "Foglio", "Particella", "Esito"))
        sheet.append(("Buccino", 3, 24, ELIGIBLE_OUTCOME))
        sheet.append(("BUCCINO", 3, 24, ELIGIBLE_OUTCOME))
        workbook.save(source)
        workbook.close()
        with (
            patch("visure.desktop.BrowserWorker", return_value=worker),
            patch.object(VisureWindow, "load_selected_model"),
            patch("visure.desktop.QFileDialog.getSaveFileName", return_value=(str(destination), "")),
        ):
            window = VisureWindow(Path("ignored.log"), Path("."))
            self.addCleanup(window.close)
            self.assertFalse(window.scrape_button.isEnabled())
            window.verify_button.click()
            self.assertFalse(window.verify_button.isEnabled())
            self.assertFalse(window.scrape_button.isEnabled())
            self.assertEqual(worker.requests, [BrowserAction.VERIFY_LOGIN])

            worker.completed.emit("Login verified", True)
            self.assertFalse(window.scrape_button.isEnabled())
            window.show_input_file(source)
            self.assertEqual(window.validation.text(), "Valid Classamento workbook")
            self.assertEqual(window.entries.text(), "2 eligible · 1 queued")
            self.assertTrue(window.scrape_button.isEnabled())
            window.scrape_button.click()
            self.assertFalse(window.verify_button.isEnabled())
            self.assertFalse(window.scrape_button.isEnabled())
            self.assertEqual(worker.requests, [BrowserAction.VERIFY_LOGIN, BrowserAction.START_JOB])
            self.assertEqual(worker.batch.workbook.source, source)
            self.assertEqual(worker.batch.destination, destination)

            worker.completed.emit("Job prepared", False)
            self.assertTrue(window.verify_button.isEnabled())
            self.assertFalse(window.scrape_button.isEnabled())

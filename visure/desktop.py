import logging
from pathlib import Path

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .browser_worker import BrowserAction, BrowserWorker
from .classamento_workbook import ClassamentoWorkbook, ClassamentoWorkbookError, read_classamento_workbook
from .input_file import check_readable_file
from .ocr_models import OCR_MODELS, ModelLoader
from .salerno_batch import SalernoBatch
from .theme import STYLESHEET

logger = logging.getLogger(__name__)


class VisureWindow(QMainWindow):
    def __init__(self, log_path: Path, model_cache: Path) -> None:
        super().__init__()
        self.model_cache = model_cache
        self.model_loader: ModelLoader | None = None
        self.ocr_session: object | None = None
        self.browser_worker: BrowserWorker | None = None
        self.workbook: ClassamentoWorkbook | None = None
        self.login_ready = False
        self.setWindowTitle("Visure")
        self.resize(760, 550)
        self.setMinimumSize(620, 510)

        page = QWidget(objectName="page")
        self.setCentralWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(36, 30, 36, 24)
        layout.setSpacing(18)

        layout.addWidget(QLabel("Visure", objectName="title"))

        file_card = QFrame(objectName="card")
        file_layout = QVBoxLayout(file_card)
        file_layout.setContentsMargins(22, 18, 22, 18)
        file_layout.setSpacing(12)
        file_layout.addWidget(QLabel("Input file", objectName="sectionTitle"))

        file_row = QHBoxLayout()
        self.file_name = QLabel("No file selected", objectName="fileName")
        self.file_name.setWordWrap(True)
        self.file_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.choose_file_button = QPushButton("Choose File…")
        self.choose_file_button.clicked.connect(self.choose_file)
        file_row.addWidget(self.file_name, stretch=1)
        file_row.addWidget(self.choose_file_button)
        file_layout.addLayout(file_row)

        status_grid = QGridLayout()
        status_grid.setHorizontalSpacing(24)
        status_grid.setColumnStretch(0, 1)
        status_grid.setColumnStretch(1, 1)
        status_grid.setColumnStretch(2, 1)
        status_grid.addWidget(QLabel("Accepted format", objectName="muted"), 0, 0)
        status_grid.addWidget(QLabel("File validation", objectName="muted"), 0, 1)
        status_grid.addWidget(QLabel("Entries detected", objectName="muted"), 0, 2)
        status_grid.addWidget(QLabel("Excel (.xlsx)"), 1, 0)
        self.validation = QLabel("Waiting for a file")
        self.validation.setTextFormat(Qt.TextFormat.PlainText)
        self.validation.setWordWrap(True)
        self.entries = QLabel("—")
        status_grid.addWidget(self.validation, 1, 1)
        status_grid.addWidget(self.entries, 1, 2)
        file_layout.addLayout(status_grid)
        layout.addWidget(file_card)

        model_row = QHBoxLayout()
        model_label = QLabel("&OCR model")
        self.model_picker = QComboBox()
        self.model_picker.addItems([model.name for model in OCR_MODELS])
        model_label.setBuddy(self.model_picker)
        self.model_picker.currentIndexChanged.connect(self.load_selected_model)
        model_row.addWidget(model_label)
        model_row.addWidget(self.model_picker, stretch=1)
        self.retry_model = QPushButton("Retry")
        self.retry_model.clicked.connect(self.load_selected_model)
        self.retry_model.hide()
        model_row.addWidget(self.retry_model)
        layout.addLayout(model_row)

        browser_card = QFrame(objectName="card")
        browser_layout = QVBoxLayout(browser_card)
        browser_layout.setContentsMargins(22, 18, 22, 18)
        browser_layout.setSpacing(12)
        browser_layout.addWidget(QLabel("Browser session", objectName="sectionTitle"))
        actions = QHBoxLayout()
        self.verify_button = QPushButton("Verify Log In", objectName="verify")
        self.verify_button.clicked.connect(self.verify_login)
        self.scrape_button = QPushButton("Start Scraping", objectName="scrape")
        self.scrape_button.clicked.connect(self.start_scraping)
        self.scrape_button.setEnabled(False)
        actions.addStretch()
        actions.addWidget(self.verify_button)
        actions.addWidget(self.scrape_button)
        browser_layout.addLayout(actions)
        layout.addWidget(browser_card)

        layout.addStretch()
        activity_log = QLabel("Activity log · logs/visure.log", objectName="muted")
        activity_log.setToolTip(str(log_path))
        layout.addWidget(activity_log)

        self.model_status = QLabel()
        status_bar = self.statusBar()
        status_bar.addPermanentWidget(self.model_status)
        status_bar.showMessage("Scraping idle")
        self.setStyleSheet(STYLESHEET)
        logger.debug("Desktop window initialized")
        self.load_selected_model()

    @Slot()
    def choose_file(self) -> None:
        logger.debug("Opening input file picker")
        filename, _ = QFileDialog.getOpenFileName(self, "Choose an input workbook", filter="Excel (*.xlsx)")
        if not filename:
            logger.debug("Input file picker closed without a selection")
            return

        self.show_input_file(Path(filename))

    def show_input_file(self, path: Path) -> None:
        self.file_name.setTextFormat(Qt.TextFormat.PlainText)
        self.file_name.setText(path.name)
        self.file_name.setToolTip(str(path))
        self.workbook = None
        self.entries.setText("—")
        self.scrape_button.setEnabled(False)
        if not check_readable_file(path):
            self.validation.setText("File unreadable")
            return
        try:
            workbook = read_classamento_workbook(path)
        except ClassamentoWorkbookError as error:
            logger.warning("step=0 phase=workbook_input outcome=invalid error_type=%s", type(error).__name__)
            self.validation.setText(str(error))
            return

        self.workbook = workbook
        self.validation.setText("Valid Classamento workbook")
        self.entries.setText(f"{workbook.eligible_rows} eligible · {len(workbook.parcels)} queued")
        logger.info(
            "step=0 phase=workbook_input outcome=validated eligible_rows=%d jobs=%d",
            workbook.eligible_rows, len(workbook.parcels),
        )
        self.scrape_button.setEnabled(self.login_ready and self.verify_button.isEnabled())

    @Slot()
    def verify_login(self) -> None:
        if not self.verify_button.isEnabled():
            return
        logger.info("step=1 action=verify_login_requested")
        self.begin_browser_action("Starting Geoweb login check")
        if self.browser_worker is None:
            worker = BrowserWorker(Path.cwd())
            worker.status.connect(self.show_browser_status)
            worker.completed.connect(self.finish_browser_action)
            self.browser_worker = worker
            worker.start()
        else:
            self.browser_worker.request(BrowserAction.VERIFY_LOGIN)

    def begin_browser_action(self, message: str) -> None:
        self.verify_button.setEnabled(False)
        self.scrape_button.setEnabled(False)
        self.choose_file_button.setEnabled(False)
        self.show_browser_status(message)

    @Slot(str)
    def show_browser_status(self, message: str) -> None:
        self.statusBar().showMessage(message)
        self.statusBar().setToolTip(message)

    @Slot(str, bool)
    def finish_browser_action(self, message: str, job_ready: bool) -> None:
        self.show_browser_status(message)
        self.login_ready = job_ready
        self.verify_button.setEnabled(True)
        self.choose_file_button.setEnabled(True)
        self.scrape_button.setEnabled(job_ready and self.workbook is not None)

    @Slot()
    def start_scraping(self) -> None:
        if not self.scrape_button.isEnabled() or self.browser_worker is None or self.workbook is None:
            return
        source = self.workbook.source
        destination, _ = QFileDialog.getSaveFileName(
            self, "Save Classamento results",
            str(source.with_name(f"{source.stem}_Classamento.xlsx")), "Excel (*.xlsx)",
        )
        if not destination:
            return
        path = Path(destination)
        if not path.suffix:
            path = path.with_suffix(".xlsx")
        try:
            batch = SalernoBatch(self.workbook, path)
        except (OSError, ValueError) as error:
            self.show_browser_status(str(error))
            return
        logger.info("phase=job_setup action=start_requested job=salerno")
        self.begin_browser_action("Starting the Salerno jobs")
        self.browser_worker.request(BrowserAction.START_JOB, batch)

    @Slot(str)
    def show_model_status(self, status: str) -> None:
        self.model_status.setText(f"OCR · {status}")
        self.model_status.setToolTip(self.model_picker.currentText())

    @Slot(object)
    def model_ready(self, session: object) -> None:
        self.ocr_session = session
        self.show_model_status("Ready")

    @Slot(str)
    def model_failed(self, message: str) -> None:
        self.show_model_status(message)
        self.retry_model.show()

    @Slot()
    def load_selected_model(self) -> None:
        if self.model_loader is not None:
            return
        model = OCR_MODELS[self.model_picker.currentIndex()]
        logger.info("Selected OCR model %s", model.name)
        if self.ocr_session is not None:
            logger.info("Releasing active OCR session before switching models")
        self.ocr_session = None
        self.model_picker.setEnabled(False)
        self.retry_model.hide()
        self.show_model_status("Starting")

        loader = ModelLoader(model, self.model_cache, Path.cwd() / "artifacts")
        self.model_loader = loader
        loader.status.connect(self.show_model_status)
        loader.loaded.connect(self.model_ready)
        loader.failed.connect(self.model_failed)
        loader.finished.connect(self.model_load_finished)
        loader.start()

    @Slot()
    def model_load_finished(self) -> None:
        if self.model_loader is not None:
            self.model_loader.deleteLater()
            self.model_loader = None
        self.model_picker.setEnabled(True)

    def stop_model_loader(self) -> None:
        if self.model_loader is not None:
            self.model_loader.requestInterruption()
            self.model_loader.wait()

    def stop_browser_worker(self) -> None:
        if self.browser_worker is not None:
            self.browser_worker.stop()

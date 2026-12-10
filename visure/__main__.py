import logging
import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from .desktop import VisureWindow
from .diagnostics import configure_logging


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Visure")
    app.setStyle("Fusion")
    log_path = Path.cwd() / "logs" / "visure.log"
    try:
        configure_logging(log_path)
    except OSError as error:
        print(f"Could not open the Visure log: {error}", file=sys.stderr)
        QMessageBox.critical(None, "Visure", f"Could not open the activity log.\n\n{error}")
        return 1

    logger = logging.getLogger(__name__)
    logger.info("Starting Visure")
    try:
        app_data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        window = VisureWindow(log_path, Path(app_data) / "models")
        window.show()
        try:
            exit_code = app.exec()
        finally:
            window.stop_browser_worker()
            window.stop_model_loader()
    except Exception:
        logger.exception("Desktop application failed")
        raise
    logger.info("Visure closed with exit code %s", exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

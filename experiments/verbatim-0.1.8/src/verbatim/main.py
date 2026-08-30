from __future__ import annotations

import ctypes
import sys

from PySide6.QtWidgets import QApplication

from .styles import APP_STYLESHEET
from .ui import MainWindow


def main() -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Orvane.Verbatim.0.1"
            )
        except Exception:
            pass
    application = QApplication(sys.argv)
    application.setApplicationName("Verbatim")
    application.setOrganizationName("Orvane")
    application.setStyle("Fusion")
    application.setStyleSheet(APP_STYLESHEET)
    window = MainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())



import argparse
from collections.abc import Callable
from pathlib import Path
import signal
import sys


class SigIntQuitter:
    def __init__(self) -> None:
        self.requested = False
        self._quit_application: Callable[[], None] | None = None

    def __call__(self, _signal_number, _frame) -> None:
        self.requested = True
        quit_application = self._quit_application
        if quit_application is not None:
            quit_application()

    def attach(self, application) -> None:
        self._quit_application = application.quit
        if self.requested:
            quit_application = self._quit_application
            if quit_application is not None:
                quit_application()

    def poll(self) -> None:
        quit_application = self._quit_application
        if self.requested and quit_application is not None:
            quit_application()


def main() -> None:
    interrupt = SigIntQuitter()
    signal.signal(signal.SIGINT, interrupt)

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from desktop.app.api.server import default_data_dir
    from desktop.app.desktop_integration import DESKTOP_FILE_NAME, ICON_PATH, install_user_desktop_entry
    from desktop.app.services.import_service import ImportService
    from desktop.app.storage.file_store import FileStore
    from desktop.app.ui.widget import DeskWidget

    parser = argparse.ArgumentParser(description="Desk local file inbox")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    arguments = parser.parse_args()

    application = QApplication([])
    interrupt.attach(application)
    signal_timer = QTimer(application)
    signal_timer.timeout.connect(interrupt.poll)
    signal_timer.start(250)
    application.setApplicationName("Desk")
    application.setOrganizationName("Desk")
    application.setDesktopFileName(DESKTOP_FILE_NAME)
    application.setWindowIcon(QIcon(str(ICON_PATH)))
    application.setQuitOnLastWindowClosed(True)
    install_user_desktop_entry(sys.argv[0])
    store = FileStore(arguments.data_dir)
    widget = DeskWidget(store, ImportService(store))
    application.aboutToQuit.connect(widget.stop_embedded_api_server)
    widget.show()
    signal.signal(signal.SIGINT, interrupt)
    if interrupt.requested:
        QTimer.singleShot(0, application.quit)
    exit_code = application.exec()
    signal_timer.stop()
    raise SystemExit(exit_code)

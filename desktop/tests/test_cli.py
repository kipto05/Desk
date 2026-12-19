from __future__ import annotations

import signal
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import Mock

from desktop.app.cli import SigIntQuitter


def test_sigint_requested_during_import_quits_once_application_is_ready() -> None:
    interrupt = SigIntQuitter()
    application = Mock()

    interrupt(signal.SIGINT, None)
    interrupt.attach(application)

    application.quit.assert_called_once_with()


def test_cli_process_exits_when_sent_sigint(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[2]
    environment = os.environ.copy()
    if environment.get("XDG_SESSION_TYPE") == "wayland" and environment.get("WAYLAND_DISPLAY"):
        environment.pop("QT_QPA_PLATFORM", None)
    elif environment.get("DISPLAY"):
        environment.pop("QT_QPA_PLATFORM", None)
    else:
        environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["XDG_DATA_HOME"] = str(tmp_path / "xdg-data")
    process = subprocess.Popen(
        [
            str(project_root / ".venv" / "bin" / "desk"),
            "--data-dir",
            str(tmp_path / "desk-data"),
        ],
        cwd=project_root,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        time.sleep(3)
        assert process.poll() is None, "Desk exited before the SIGINT was sent"
        process.send_signal(signal.SIGINT)
        _, stderr = process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        _, stderr = process.communicate(timeout=5)
        raise AssertionError(f"Desk CLI did not exit after SIGINT: {stderr}")

    assert process.returncode == 0, stderr
    applications = Path(environment["XDG_DATA_HOME"]) / "applications"
    desktop_file = applications / "desk.desktop"
    assert desktop_file.is_file()
    installed_icon = Path(environment["XDG_DATA_HOME"]) / "icons/hicolor/scalable/apps/desk.svg"
    assert f"Icon={installed_icon}" in desktop_file.read_text(encoding="utf-8")
    assert installed_icon.is_file()


def test_cli_process_exits_when_the_window_is_closed(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[2]
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["XDG_DATA_HOME"] = str(tmp_path / "xdg-data")
    script = """
from PySide6.QtCore import QTimer
from desktop.app.ui.widget import DeskWidget
original_show = DeskWidget.show
def show_then_close(self):
    original_show(self)
    QTimer.singleShot(500, self.close)
DeskWidget.show = show_then_close
from desktop.app.cli import main
main()
"""
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            script,
            "--data-dir",
            str(tmp_path / "desk-data"),
        ],
        cwd=project_root,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _, stderr = process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        _, stderr = process.communicate(timeout=5)
        raise AssertionError(f"Desk CLI did not exit after window close: {stderr}")

    assert process.returncode == 0, stderr
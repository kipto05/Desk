from __future__ import annotations

import os
from pathlib import Path
import tempfile


DESKTOP_ID = "desk.desktop"
DESKTOP_FILE_NAME = "desk"
ICON_PATH = Path(__file__).parent / "assets" / "desk.svg"


def _atomic_write(path: Path, content: str) -> None:
    temporary_file = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        delete=False,
    )
    temporary_path = Path(temporary_file.name)
    try:
        with temporary_file:
            temporary_file.write(content)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def install_user_desktop_entry(executable: str | Path, data_home: Path | None = None) -> Path | None:
    executable_path = Path(executable).expanduser()
    if not executable_path.is_file() or not os.access(executable_path, os.X_OK):
        return None

    if data_home is None:
        configured_data_home = os.environ.get("XDG_DATA_HOME")
        data_home = Path(configured_data_home) if configured_data_home else Path.home() / ".local" / "share"
    if not data_home.is_absolute():
        data_home = Path.home() / ".local" / "share"

    applications_dir = data_home / "applications"
    icon_dir = data_home / "icons" / "hicolor" / "scalable" / "apps"
    applications_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    icon_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    icon_target = icon_dir / "desk.svg"
    _atomic_write(icon_target, ICON_PATH.read_text(encoding="utf-8"))

    escaped_executable = str(executable_path.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    desktop_entry = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Desk\n"
        "Comment=Private desktop inbox\n"
        f'Exec="{escaped_executable}"\n'
        f"Icon={icon_target}\n"
        "Terminal=false\n"
        "StartupNotify=true\n"
        "StartupWMClass=Desk\n"
        "Categories=Utility;FileTransfer;\n"
    )
    desktop_file = applications_dir / DESKTOP_ID
    _atomic_write(desktop_file, desktop_entry)
    return desktop_file
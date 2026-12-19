from pathlib import Path

from desktop.app.desktop_integration import DESKTOP_ID, ICON_PATH, install_user_desktop_entry


def test_installs_desk_as_its_own_user_application(tmp_path: Path) -> None:
    executable = tmp_path / "bin" / "desk"
    executable.parent.mkdir()
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)

    desktop_file = install_user_desktop_entry(executable, tmp_path / "xdg-data")

    assert desktop_file == tmp_path / "xdg-data" / "applications" / DESKTOP_ID
    assert desktop_file is not None
    contents = desktop_file.read_text(encoding="utf-8")
    installed_icon = tmp_path / "xdg-data" / "icons" / "hicolor" / "scalable" / "apps" / "desk.svg"
    assert "Name=Desk" in contents
    assert f'Exec="{executable.resolve()}"' in contents
    assert f"Icon={installed_icon}" in contents
    assert "StartupWMClass=Desk" in contents
    assert installed_icon.read_text(encoding="utf-8") == ICON_PATH.read_text(encoding="utf-8")


def test_skips_desktop_entry_when_launcher_does_not_exist(tmp_path: Path) -> None:
    assert install_user_desktop_entry(tmp_path / "missing-desk", tmp_path / "xdg-data") is None
    assert not (tmp_path / "xdg-data").exists()


def test_skips_desktop_entry_for_non_executable_script(tmp_path: Path) -> None:
    script = tmp_path / "cli.py"
    script.write_text("print('not a launcher')\n", encoding="utf-8")

    assert install_user_desktop_entry(script, tmp_path / "xdg-data") is None
    assert not (tmp_path / "xdg-data").exists()
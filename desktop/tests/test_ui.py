import time
from pathlib import Path
from unittest.mock import Mock
from datetime import UTC, datetime, timedelta

from PySide6.QtCore import QMimeData, QPointF, QSettings, QUrl, Qt
from PySide6.QtGui import QDropEvent, QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QToolButton

from desktop.app.api.embedded_server import PairingSession
from desktop.app.services.import_service import ImportService
from desktop.app.storage.file_store import FileStore
from desktop.app.storage.models import PairedDevice
from desktop.app.ui.pairing_dialog import PairingDialog
from desktop.app.ui.widget import DeskWidget


def finish_imports(widget: DeskWidget, qapp) -> None:
    deadline = time.monotonic() + 5
    busy_states = {"Importing…", "Removing…"}
    while widget.status_label.text() in busy_states and time.monotonic() < deadline:
        qapp.processEvents()
        QTest.qWait(10)
    assert widget.status_label.text() not in busy_states


def fake_clipboard(monkeypatch):
    clipboard = Mock()
    clipboard.mimeData.return_value = QMimeData()
    clipboard.image.return_value = QImage()
    monkeypatch.setattr(QApplication, "clipboard", staticmethod(lambda: clipboard))
    return clipboard


def test_widget_restores_preferences_and_clamps_opacity(tmp_path: Path, qapp) -> None:
    settings_path = tmp_path / "settings.ini"
    settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
    settings.setValue("opacity", 45)
    settings.setValue("expanded", False)
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(store, ImportService(store), settings)

    assert widget.opacity_slider.value() == 45
    assert widget.drop_label.isHidden()
    assert not hasattr(widget, "always_on_top")
    widget.set_opacity(10)
    assert widget.opacity_label.text() == "30% idle"
    widget.toggle_expanded()

    assert not widget.drop_label.isHidden()
    settings.sync()
    assert settings.value("opacity", type=int) == 30
    assert settings.value("expanded", type=bool) is True
    widget.close()


def test_window_close_quits_instead_of_hiding_when_tray_is_available(
    tmp_path: Path,
    qapp,
) -> None:
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    widget._embedded_api_server = Mock()
    tray = Mock()
    widget._tray = tray
    widget.show()

    assert widget.close()
    assert not widget.isVisible()
    tray.hide.assert_called_once()
    widget._embedded_api_server.stop.assert_called_once()


def test_phone_status_displays_online_and_offline_from_persisted_activity(
    tmp_path: Path,
    qapp,
) -> None:
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    assert widget.phone_status_label.text() == "Phone offline"
    now = datetime.now(UTC).isoformat()
    device = PairedDevice("phone-id", "Android phone", now, "token-hash")
    store.database.add_device(device)
    widget.refresh_phone_status()
    assert widget.phone_status_label.text() == "Phone online"

    stale_time = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    store.database.touch_device(device.id, stale_time)
    widget.refresh_phone_status()
    assert widget.phone_status_label.text() == "Phone offline"
    widget.close()


def test_pairing_dialog_renders_qr_and_expiration_status(qapp) -> None:
    dialog = PairingDialog(
        PairingSession(
            server_url="https://192.168.1.25:8765",
            certificate_fingerprint="ab" * 32,
            qr_payload='{"version":1,"pairing_code":"test"}',
            expires_in_seconds=120,
        )
    )

    assert not dialog.qr_label.pixmap().isNull()
    assert dialog.expiry_label.text().startswith("Scan with Desk Inbox")
    dialog.close()


def test_multiple_file_drop_copies_sources_and_restores_recent_items(tmp_path: Path, qapp) -> None:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_bytes(b"first contents")
    second.write_bytes(b"second contents")
    sources = {first: first.read_bytes(), second: second.read_bytes()}
    store = FileStore(tmp_path / "managed")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    widget = DeskWidget(store, ImportService(store), settings)
    mime_data = QMimeData()
    mime_data.setUrls([QUrl.fromLocalFile(str(first)), QUrl.fromLocalFile(str(second))])
    event = QDropEvent(
        QPointF(0, 0),
        Qt.DropAction.CopyAction,
        mime_data,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )

    widget.dropEvent(event)
    finish_imports(widget, qapp)

    assert event.isAccepted()
    assert first.read_bytes() == sources[first]
    assert second.read_bytes() == sources[second]
    assert {item.name for item in store.list_items()} == {"first.txt", "second.txt"}
    assert widget.recent_list.count() == 2

    reopened = DeskWidget(store, ImportService(store), settings)
    assert reopened.recent_list.count() == 2
    assert {
        reopened.recent_list.itemWidget(reopened.recent_list.item(index)).findChild(QLabel).text()
        for index in range(2)
    } == {
        "first.txt",
        "second.txt",
    }
    widget.close()
    reopened.close()


def test_recent_file_row_has_one_filename_display_source(tmp_path: Path, qapp) -> None:
    source = tmp_path / "recent.txt"
    source.write_text("recent contents", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    item = ImportService(store).import_file(source)
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    list_item = widget.recent_list.item(0)
    row = widget.recent_list.itemWidget(list_item)
    name_label = row.findChild(QLabel)

    assert name_label is not None
    assert name_label.text() == item.name
    assert list_item.text() == ""
    assert list_item.data(Qt.ItemDataRole.AccessibleTextRole) == item.name
    widget.close()


def test_clipboard_file_urls_and_image_are_imported(tmp_path: Path, qapp, monkeypatch) -> None:
    source = tmp_path / "clipboard.txt"
    source.write_text("clipboard file", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(store, ImportService(store), QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    clipboard = fake_clipboard(monkeypatch)

    files = QMimeData()
    files.setUrls([QUrl.fromLocalFile(str(source))])
    clipboard.mimeData.return_value = files
    widget.paste_clipboard()
    finish_imports(widget, qapp)

    assert store.list_items()[0].name == "clipboard.txt"
    assert source.read_text(encoding="utf-8") == "clipboard file"

    image = QImage(2, 2, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.red)
    image_data = QMimeData()
    image_data.setImageData(image)
    clipboard.mimeData.return_value = image_data
    clipboard.image.return_value = image
    widget.paste_clipboard()
    finish_imports(widget, qapp)

    image_item = next(item for item in store.list_items() if item.name.endswith(".png"))
    assert store.open_path(image_item.id).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    widget.close()


def test_clipboard_text_requires_confirmation_and_remote_url_is_a_message(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    clipboard = fake_clipboard(monkeypatch)
    text = QMimeData()
    text.setText("explicit clipboard text")
    clipboard.mimeData.return_value = text
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.No,
    )

    widget.paste_clipboard()

    assert store.list_items() == []
    assert widget.message_service.list_messages() == []

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )
    widget.paste_clipboard()

    assert store.list_items() == []
    messages = widget.message_service.list_messages()
    assert len(messages) == 1
    assert messages[0].text == "explicit clipboard text"
    assert messages[0].sender == "desk"

    remote_url = QMimeData()
    remote_url.setUrls([QUrl("https://example.invalid/file.txt")])
    clipboard.mimeData.return_value = remote_url
    widget.paste_clipboard()

    assert store.list_items() == []
    messages = widget.message_service.list_messages()
    assert len(messages) == 2
    assert messages[0].text == "https://example.invalid/file.txt"
    assert messages[0].sender == "desk"
    assert widget.status_label.text() == "Message sent"
    widget.close()


def test_desktop_message_view_sends_text_separately_from_files(tmp_path: Path, qapp) -> None:
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    widget.messages_button.click()
    assert widget.data_stack.currentWidget() is widget.message_page
    widget.message_input.setText("A message from desktop")
    widget.send_message_button.click()

    messages = widget.message_service.list_messages()
    assert len(messages) == 1
    assert messages[0].text == "A message from desktop"
    assert messages[0].sender == "desk"
    assert store.list_items() == []
    assert widget.status_label.text() == "Message sent"
    widget.close()


def test_recent_files_can_be_dragged_out_as_copy_urls(tmp_path: Path, qapp) -> None:
    source = tmp_path / "phone-share.txt"
    source.write_text("shared from phone", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    item = ImportService(store).import_file(source)
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    staging_directory = tmp_path / "drag-staging"
    staging_directory.mkdir()
    mime_data = widget.recent_list._drag_mime_data([widget.recent_list.item(0)], staging_directory)

    assert mime_data.hasUrls()
    dragged_path = Path(mime_data.urls()[0].toLocalFile())
    assert dragged_path.name == "phone-share.txt"
    assert dragged_path.is_file()
    assert not dragged_path.is_symlink()
    assert dragged_path.read_text(encoding="utf-8") == "shared from phone"
    assert dragged_path.resolve() != store.open_path(item.id)
    dragged_path.write_text("changed by external target", encoding="utf-8")
    with store.open_file(item.id) as managed_file:
        assert managed_file.read() == b"shared from phone"
    assert source.read_text(encoding="utf-8") == "shared from phone"
    widget.close()


def test_widget_drag_out_supports_multiple_files_with_display_names(tmp_path: Path, qapp) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    first_source = tmp_path / "first-source.txt"
    second_source = tmp_path / "second-source.md"
    first_source.write_text("first", encoding="utf-8")
    second_source.write_text("second", encoding="utf-8")
    first = importer.import_file(first_source)
    second = importer.import_file(second_source)
    widget = DeskWidget(
        store,
        importer,
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    staging_directory = tmp_path / "drag-staging"
    staging_directory.mkdir()

    mime_data = widget.recent_list._drag_mime_data(
        [widget.recent_list.item(0), widget.recent_list.item(1)],
        staging_directory,
    )

    paths = [Path(url.toLocalFile()) for url in mime_data.urls()]
    assert [path.name for path in paths] == [second.name, first.name]
    assert [path.read_text(encoding="utf-8") for path in paths] == ["second", "first"]
    assert all(not path.is_symlink() for path in paths)
    assert [path.resolve() for path in paths] != [store.open_path(second.id), store.open_path(first.id)]
    assert first_source.read_text(encoding="utf-8") == "first"
    assert second_source.read_text(encoding="utf-8") == "second"
    widget.close()


def test_drag_gesture_waits_for_staged_copy_and_exports_display_named_url(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    source = tmp_path / "phone-share.txt"
    source.write_text("shared from phone", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    importer.import_file(source)
    widget = DeskWidget(
        store,
        importer,
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    captured = []

    class RecordingDrag:
        def __init__(self, _parent) -> None:
            self.mime_data = None

        def setMimeData(self, mime_data) -> None:
            self.mime_data = mime_data

        def exec(self, *_args):
            path = Path(self.mime_data.urls()[0].toLocalFile())
            captured.append((path.name, path.read_bytes(), path.is_symlink(), path.exists()))
            return Qt.DropAction.CopyAction

    monkeypatch.setattr("desktop.app.ui.widget.QDrag", RecordingDrag)
    monkeypatch.setattr(
        QApplication,
        "mouseButtons",
        staticmethod(lambda: Qt.MouseButton.LeftButton),
    )
    widget.recent_list.item(0).setSelected(True)

    widget.recent_list.startDrag(Qt.DropAction.CopyAction)

    assert captured == [("phone-share.txt", b"shared from phone", False, True)]
    assert source.read_text(encoding="utf-8") == "shared from phone"
    with store.open_file(store.list_items()[0].id) as managed_file:
        assert managed_file.read() == b"shared from phone"
    assert widget.status_label.text() == "Drag complete"
    widget.close()


def test_widget_does_not_expose_always_on_top_control(tmp_path: Path, qapp) -> None:
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    assert not hasattr(widget, "always_on_top")
    assert not widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    widget.close()


def test_remove_button_requires_confirmation_and_deletes_only_desk_copy(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    source = tmp_path / "keep.txt"
    source.write_text("keep the original", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    item = ImportService(store).import_file(source)
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    row = widget.recent_list.itemWidget(widget.recent_list.item(0))
    remove_button = row.findChild(QToolButton, "removeItemButton")
    assert remove_button is not None
    assert remove_button.accessibleName() == f"Remove {item.name} from Desk"

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.No,
    )
    remove_button.click()
    assert store.get_item(item.id) == item

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )
    remove_button.click()
    finish_imports(widget, qapp)

    assert store.get_item(item.id) is None
    assert not (store.files_dir / item.id).exists()
    assert source.read_text(encoding="utf-8") == "keep the original"
    assert widget.recent_list.count() == 0
    widget.close()


def test_clear_all_button_removes_managed_files_only_after_confirmation(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    sources = [tmp_path / "one.txt", tmp_path / "two.txt"]
    for source in sources:
        source.write_text(source.name, encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    items = [importer.import_file(source) for source in sources]
    transfer_id = store.database.create_download_transfer(items[0])
    store.database.finish_transfer(transfer_id, "completed")
    widget = DeskWidget(
        store,
        importer,
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.No,
    )
    widget.clear_all_button.click()
    assert len(store.list_items()) == 2

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )
    widget.clear_all_button.click()
    finish_imports(widget, qapp)

    assert store.list_items() == []
    assert widget.recent_list.count() == 0
    assert [source.read_text(encoding="utf-8") for source in sources] == ["one.txt", "two.txt"]
    transfer = next(record for record in store.database.list_transfers() if record.id == transfer_id)
    assert transfer.item_id is None
    widget.close()


def test_compact_widget_keeps_paste_and_drop_entry_points_visible(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("expanded", False)
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(store, ImportService(store), settings)

    assert not widget.paste_button.isHidden()
    assert not widget.compact_hint.isHidden()
    assert widget.pair_phone_button.isHidden()
    assert widget.compact_hint.text() == "Drop files"
    assert widget.acceptDrops()
    assert widget.drop_label.isHidden()
    assert widget.choose_button.isHidden()

    clipboard_source = tmp_path / "clipboard.txt"
    clipboard_source.write_text("paste from compact strip", encoding="utf-8")
    clipboard = fake_clipboard(monkeypatch)
    clipboard_data = QMimeData()
    clipboard_data.setUrls([QUrl.fromLocalFile(str(clipboard_source))])
    clipboard.mimeData.return_value = clipboard_data
    widget.paste_button.click()
    finish_imports(widget, qapp)

    drop_source = tmp_path / "drop.txt"
    drop_source.write_text("drop on compact strip", encoding="utf-8")
    drop_data = QMimeData()
    drop_data.setUrls([QUrl.fromLocalFile(str(drop_source))])
    drop_event = QDropEvent(
        QPointF(0, 0),
        Qt.DropAction.CopyAction,
        drop_data,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.dropEvent(drop_event)
    finish_imports(widget, qapp)

    assert drop_event.isAccepted()
    assert clipboard_source.read_text(encoding="utf-8") == "paste from compact strip"
    assert drop_source.read_text(encoding="utf-8") == "drop on compact strip"
    assert {item.name for item in store.list_items()} == {"clipboard.txt", "drop.txt"}
    widget.close()


def test_xwayland_keeps_opacity_without_always_on_top_control(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "xcb")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    assert not hasattr(widget, "always_on_top")
    assert not widget.opacity_slider.isHidden()
    assert not widget.opacity_label.isHidden()
    widget.set_opacity(63)
    assert abs(widget.windowOpacity() - 0.63) < 0.01
    widget.close()


def test_x11_exposes_opacity_without_always_on_top_control(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "xcb")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    assert not hasattr(widget, "always_on_top")
    assert not widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert not widget.settings_button.isHidden()
    widget.settings_button.click()
    qapp.processEvents()
    assert widget.opacity_menu.isVisible()
    assert not widget.opacity_slider.isHidden()
    assert not widget.opacity_label.isHidden()
    widget.opacity_menu.hide()
    widget.close()


def test_x11_compact_strip_keeps_opacity_control_available(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "xcb")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("expanded", False)
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(store, ImportService(store), settings)

    assert not widget.settings_button.isHidden()
    widget.settings_button.click()
    qapp.processEvents()
    assert widget.opacity_menu.isVisible()
    assert not widget.opacity_slider.isHidden()
    assert not widget.opacity_label.isHidden()
    widget.opacity_slider.setValue(63)
    assert widget.opacity_slider.value() == 63
    widget.opacity_menu.hide()
    widget._set_window_in_use(False)
    assert abs(widget.windowOpacity() - 0.63) < 0.01
    widget.close()


def test_window_is_full_opacity_when_active_and_restores_idle_setting(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "xcb")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("opacity", 63)
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(store, ImportService(store), settings)

    assert abs(widget.windowOpacity() - 0.63) < 0.01
    widget._set_window_in_use(True)
    assert widget.windowOpacity() == 1.0
    widget.opacity_slider.setValue(48)
    assert widget.windowOpacity() == 1.0
    widget._set_window_in_use(False)
    assert abs(widget.windowOpacity() - 0.48) < 0.01
    assert settings.value("opacity", type=int) == 48
    widget.close()


def test_wayland_hides_unsupported_opacity(
    tmp_path: Path,
    qapp,
    monkeypatch,
) -> None:
    monkeypatch.setattr(QGuiApplication, "platformName", lambda: "wayland")
    store = FileStore(tmp_path / "managed")
    widget = DeskWidget(
        store,
        ImportService(store),
        QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )

    assert not widget._supports_window_opacity
    widget.settings_button.click()
    qapp.processEvents()
    assert widget.opacity_menu.isVisible()
    assert not widget.opacity_slider.isEnabled()
    assert "unavailable" in widget.opacity_hint.text().casefold()
    widget.opacity_menu.hide()
    widget.set_opacity(60)
    assert widget.windowOpacity() == 1.0
    widget.close()

from __future__ import annotations

import os
import sqlite3
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QByteArray,
    QBuffer,
    QEvent,
    QEventLoop,
    QIODevice,
    QMimeData,
    QSize,
    QSettings,
    QRunnable,
    QObject,
    QThreadPool,
    QTimer,
    Qt,
    Signal,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDrag,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QIcon,
    QMouseEvent,
    QPalette,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QInputDialog,
    QLineEdit,
    QMenu,
    QPushButton,
    QSlider,
    QSizePolicy,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
    QStackedWidget,
)

from desktop.app.desktop_integration import ICON_PATH as DESK_ICON_PATH
from desktop.app.services.import_service import ImportService
from desktop.app.services.message_service import (
    MAX_MESSAGE_BYTES,
    InvalidMessageError,
    MessageService,
)
from desktop.app.services.presence import is_device_online
from desktop.app.api.embedded_server import (
    EmbeddedApiServer,
    default_private_lan_address,
    validate_private_lan_address,
)
from desktop.app.storage.file_store import FileStore, InvalidFileError, sanitize_display_name
from desktop.app.storage.models import ManagedItem
from desktop.app.ui.pairing_dialog import PairingDialog

SETTINGS_ICON_PATH = Path(__file__).parent.parent / "assets" / "settings.svg"


class WorkerSignals(QObject):
    finished = Signal(object, object)
    failed = Signal(object, str)


class ManagedFileDragRow(QWidget):
    def __init__(
        self,
        drag_list: ManagedFileListWidget,
        item: QListWidgetItem,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.drag_list = drag_list
        self.item = item
        self._drag_start_position = None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_position = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._drag_start_position is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._drag_start_position).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            if not self.item.isSelected():
                self.drag_list.clearSelection()
                self.item.setSelected(True)
            self.drag_list.startDrag(Qt.DropAction.CopyAction)
            self._drag_start_position = None
            return
        super().mouseMoveEvent(event)


class DragPreparationWorker(QRunnable):
    def __init__(
        self,
        items: list[tuple[str, str]],
        temporary_directory: tempfile.TemporaryDirectory,
        copy_item: Callable[[str, Path], None],
    ) -> None:
        super().__init__()
        self.items = items
        self.temporary_directory = temporary_directory
        self.copy_item = copy_item
        self.signals = WorkerSignals()

    def run(self) -> None:
        staging_directory = Path(self.temporary_directory.name)
        paths = []
        try:
            for index, (item_id, display_name) in enumerate(self.items):
                item_directory = staging_directory / str(index)
                item_directory.mkdir()
                staged_path = item_directory / sanitize_display_name(display_name)
                self.copy_item(item_id, staged_path)
                paths.append(staged_path)
        except Exception:
            self.temporary_directory.cleanup()
            self.signals.failed.emit(self, "Unable to prepare the selected file(s) for dragging.")
        else:
            self.signals.finished.emit(self, (self.temporary_directory, paths))


class ImportWorker(QRunnable):
    def __init__(self, task: Callable[[], object]) -> None:
        super().__init__()
        self.task = task
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self.task()
        except Exception:
            self.signals.failed.emit(self, "Import failed. Check that the source and Desk storage are available.")
        else:
            self.signals.finished.emit(self, result)


class ManagedFileListWidget(QListWidget):
    drag_status_changed = Signal(str)

    def __init__(self, copy_item: Callable[[str, Path], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._copy_item = copy_item
        self._drag_workers: set[DragPreparationWorker] = set()
        self._drag_preparing = False
        self._drag_wait_loop: QEventLoop | None = None
        self._prepared_drag_data: tuple[tempfile.TemporaryDirectory, list[Path]] | None = None
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragOnly)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    @staticmethod
    def _item_name(item: QListWidgetItem) -> str:
        name = item.data(Qt.ItemDataRole.AccessibleTextRole)
        return name if isinstance(name, str) else item.text()

    def _drag_mime_data(self, items: list[QListWidgetItem], staging_directory: Path) -> QMimeData:
        mime_data = QMimeData()
        urls = []
        for index, item in enumerate(items):
            item_id = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(item_id, str):
                continue
            item_directory = staging_directory / str(index)
            item_directory.mkdir()
            staged_path = item_directory / sanitize_display_name(self._item_name(item))
            try:
                self._copy_item(item_id, staged_path)
            except (InvalidFileError, OSError):
                staged_path.unlink(missing_ok=True)
                continue
            urls.append(QUrl.fromLocalFile(str(staged_path)))
        mime_data.setUrls(urls)
        return mime_data

    def startDrag(self, _supported_actions: Qt.DropAction) -> None:
        if self._drag_preparing:
            return
        items = [
            (item_id, self._item_name(item))
            for item in self.selectedItems()
            if isinstance((item_id := item.data(Qt.ItemDataRole.UserRole)), str)
        ]
        if not items:
            return

        temporary_directory = tempfile.TemporaryDirectory(prefix="desk-drag-")
        worker = DragPreparationWorker(items, temporary_directory, self._copy_item)
        worker.signals.finished.connect(self._drag_preparation_finished)
        worker.signals.failed.connect(self._drag_preparation_failed)
        self._drag_workers.add(worker)
        self._drag_preparing = True
        self._prepared_drag_data = None
        self._drag_wait_loop = QEventLoop(self)
        self.drag_status_changed.emit("Preparing file(s) for drag…")
        QThreadPool.globalInstance().start(worker)
        try:
            self._drag_wait_loop.exec()
        finally:
            self._drag_wait_loop = None
            self._drag_preparing = False
        staged_data = self._prepared_drag_data
        self._prepared_drag_data = None
        if staged_data is None:
            return
        temporary_directory, paths = staged_data
        try:
            if not paths:
                self.drag_status_changed.emit("Selected file(s) are no longer available")
                return
            if not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
                self.drag_status_changed.emit("Drag cancelled")
                return
            mime_data = QMimeData()
            mime_data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
            drag = QDrag(self)
            drag.setMimeData(mime_data)
            result = drag.exec(Qt.DropAction.CopyAction, Qt.DropAction.CopyAction)
            self.drag_status_changed.emit("Drag complete" if result else "Drag cancelled")
        finally:
            temporary_directory.cleanup()

    def _drag_preparation_finished(self, worker: DragPreparationWorker, staged_data: object) -> None:
        self._drag_workers.discard(worker)
        self._prepared_drag_data = staged_data
        if self._drag_wait_loop is not None:
            self._drag_wait_loop.quit()

    def _drag_preparation_failed(self, worker: DragPreparationWorker, message: str) -> None:
        self._drag_workers.discard(worker)
        self.drag_status_changed.emit(message)
        if self._drag_wait_loop is not None:
            self._drag_wait_loop.quit()


class DeskWidget(QMainWindow):
    def __init__(
            self,
            store: FileStore,
            importer: ImportService,
            settings: QSettings | None = None,
    ) -> None:
        super().__init__()
        self.store = store
        self.importer = importer
        self.message_service = MessageService(store.database)
        self._embedded_api_server = EmbeddedApiServer(store, importer)
        self.settings = settings or QSettings("Desk", "Desk")
        self._quitting = False
        self._expanded = self._setting_bool("expanded", True)
        self._idle_opacity = self._setting_int("opacity", 100, 30, 100)
        self._window_in_use = False
        self._showing_messages = False
        self._message_ids: tuple[str, ...] = ()
        platform_name = QGuiApplication.platformName().casefold()
        self._supports_window_opacity = not platform_name.startswith("wayland")
        self._threads = QThreadPool.globalInstance()
        self._workers: set[ImportWorker] = set()
        self._tray: QSystemTrayIcon | None = None
        self._deletion_in_progress = False

        self.setWindowTitle("Desk")
        self.setWindowIcon(QIcon(str(DESK_ICON_PATH)))
        self.setMinimumSize(340, 270)
        self.setWindowFlags(Qt.WindowType.Window)
        self.setAcceptDrops(True)

        central = QWidget(self)
        central.setObjectName("deskSurface")
        self.setCentralWidget(central)
        self.content_layout = QVBoxLayout(central)
        self.content_layout.setContentsMargins(14, 12, 14, 14)
        self.content_layout.setSpacing(10)
        dark_theme = self.palette().color(QPalette.ColorRole.Window).lightness() < 128
        colors = (
            {
                "background": "#151b23",
                "surface": "#202a35",
                "hover": "#2c3946",
                "border": "#435363",
                "text": "#f1f5f9",
                "muted": "#b0bdc9",
                "accent": "#67d7c3",
                "accent_text": "#10201d",
            }
            if dark_theme
            else {
                "background": "#f3f6f9",
                "surface": "#ffffff",
                "hover": "#e9eff4",
                "border": "#d2dce5",
                "text": "#1c2732",
                "muted": "#586979",
                "accent": "#176f65",
                "accent_text": "#ffffff",
            }
        )
        self.setStyleSheet(
            f"""
            QWidget#deskSurface {{ background-color: {colors['background']}; color: {colors['text']}; }}
            QLabel#deskTitle {{ font-size: 17px; font-weight: 700; }}
            QLabel#compactDropHint {{ color: {colors['muted']}; font-size: 12px; }}
            QLabel#phoneStatusLabel {{ font-size: 12px; font-weight: 600; }}
            QLabel#dropZone {{
                background-color: {colors['surface']};
                border: 1px dashed {colors['border']};
                border-radius: 12px;
                padding: 16px;
                color: {colors['muted']};
                font-size: 13px;
            }}
            QLabel#statusLabel {{ color: {colors['muted']}; font-size: 12px; }}
            QListWidget {{ border: none; background: transparent; outline: none; }}
            QListWidget::item {{ background-color: {colors['surface']}; border-radius: 10px; margin: 3px 0; }}
            QPushButton {{ min-height: 34px; padding: 6px 12px; border: 1px solid {colors['border']};
                           border-radius: 10px; background-color: {colors['surface']}; color: {colors['text']}; }}
            QPushButton:hover {{ border-color: {colors['accent']}; background-color: {colors['hover']}; }}
            QPushButton:focus {{ border: 2px solid {colors['accent']}; }}
            QPushButton#primaryAction {{
                background-color: {colors['accent']};
                color: {colors['accent_text']};
                border: none;
                font-weight: 600;
            }}
            QPushButton#pasteButton {{ font-weight: 600; }}
            QPushButton#textAction {{ border: none; padding: 5px 8px; background: transparent; }}
            QToolButton#removeItemButton {{ border: none; border-radius: 14px; color: {colors['muted']};
                                            font-size: 18px; min-width: 28px; min-height: 28px; }}
            QToolButton#removeItemButton:hover {{ background-color: {colors['hover']}; }}
            QToolButton#settingsButton {{ border: none; border-radius: 8px; min-width: 30px; min-height: 30px; }}
            QToolButton#settingsButton:hover {{ background-color: {colors['hover']}; }}
            """
        )
        self._online_color = colors["accent"]
        self._offline_color = colors["muted"]

        header = QHBoxLayout()
        header.setSpacing(8)
        self.title_label = QLabel("Desk")
        self.title_label.setObjectName("deskTitle")
        self.compact_hint = QLabel("Drop files")
        self.compact_hint.setObjectName("compactDropHint")
        self.paste_button = QPushButton("Paste")
        self.paste_button.setObjectName("pasteButton")
        self.paste_button.setAccessibleName("Import clipboard content")
        self.paste_button.clicked.connect(self.paste_clipboard)
        self.settings_button = QToolButton()
        self.settings_button.setObjectName("settingsButton")
        self.settings_button.setIcon(QIcon(str(SETTINGS_ICON_PATH)))
        self.settings_button.setIconSize(QSize(18, 18))
        self.settings_button.setToolTip("Inactive opacity settings")
        self.settings_button.setAccessibleName("Desk settings: inactive opacity")
        self.settings_button.clicked.connect(self._show_opacity_settings)
        self.expand_button = QPushButton()
        self.expand_button.setAccessibleName("Collapse or expand Desk")
        self.expand_button.clicked.connect(self.toggle_expanded)
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.compact_hint)
        header.addWidget(self.paste_button)
        header.addWidget(self.settings_button)
        header.addWidget(self.expand_button)
        self.content_layout.addLayout(header)

        self.drop_label = QLabel("Drop files or folders")
        self.drop_label.setObjectName("dropZone")
        self.drop_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_label.setMinimumHeight(86)
        self.content_layout.addWidget(self.drop_label)

        actions = QHBoxLayout()
        self.choose_button = QPushButton("Add files")
        self.choose_button.setObjectName("primaryAction")
        self.choose_button.clicked.connect(self.choose_files)
        actions.addWidget(self.choose_button)
        self.pair_phone_button = QPushButton("Pair phone")
        self.pair_phone_button.setAccessibleName("Pair a phone with Desk")
        self.pair_phone_button.setToolTip("Show a one-time secure pairing QR for Desk Inbox")
        self.pair_phone_button.clicked.connect(self.pair_phone)
        actions.addWidget(self.pair_phone_button)
        actions.addStretch(1)
        self.content_layout.addLayout(actions)

        self.status_label = QLabel("Ready")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setWordWrap(True)
        self.phone_status_label = QLabel("Phone offline")
        self.phone_status_label.setObjectName("phoneStatusLabel")
        self.phone_status_label.setAccessibleName("Paired phone connection status")
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self.phone_status_label)
        self.content_layout.addLayout(status_row)

        recent_header = QHBoxLayout()
        self.recent_label = QLabel("Recent files")
        self.messages_button = QPushButton("Messages")
        self.messages_button.setObjectName("textAction")
        self.messages_button.setAccessibleName("Show Desk messages")
        self.messages_button.clicked.connect(self.toggle_messages_view)
        self.clear_all_button = QPushButton("Remove all")
        self.clear_all_button.setObjectName("textAction")
        self.clear_all_button.setAccessibleName("Remove all files from Desk")
        self.clear_all_button.clicked.connect(self.clear_all_items)
        recent_header.addWidget(self.recent_label)
        recent_header.addStretch(1)
        recent_header.addWidget(self.messages_button)
        recent_header.addWidget(self.clear_all_button)
        self.content_layout.addLayout(recent_header)
        self.recent_list = ManagedFileListWidget(self._copy_managed_item_for_drag)
        self.recent_list.drag_status_changed.connect(self.status_label.setText)
        self.recent_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.recent_list.setAccessibleName("Recently imported files")
        self.recent_list.setSpacing(2)
        self.message_page = QWidget()
        message_layout = QVBoxLayout(self.message_page)
        message_layout.setContentsMargins(0, 0, 0, 0)
        message_layout.setSpacing(6)
        self.messages_placeholder = QLabel("No messages yet")
        self.messages_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.messages_placeholder.setObjectName("compactDropHint")
        self.messages_list = QListWidget()
        self.messages_list.setAccessibleName("Desk message history")
        self.messages_list.setSpacing(2)
        message_layout.addWidget(self.messages_placeholder)
        message_layout.addWidget(self.messages_list, 1)
        message_composer = QHBoxLayout()
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("Write a message")
        self.message_input.setAccessibleName("Message to phone")
        self.message_input.returnPressed.connect(self.send_message)
        self.send_message_button = QPushButton("Send")
        self.send_message_button.setObjectName("primaryAction")
        self.send_message_button.clicked.connect(self.send_message)
        message_composer.addWidget(self.message_input, 1)
        message_composer.addWidget(self.send_message_button)
        message_layout.addLayout(message_composer)
        self.data_stack = QStackedWidget()
        self.data_stack.addWidget(self.recent_list)
        self.data_stack.addWidget(self.message_page)
        self.content_layout.addWidget(self.data_stack, 1)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(30, 100)
        self.opacity_slider.setValue(self._idle_opacity)
        self.opacity_slider.setAccessibleName("Inactive window opacity")
        self.opacity_slider.setToolTip("Opacity used while Desk is not active")
        self.opacity_slider.valueChanged.connect(self.set_opacity)
        self.opacity_label = QLabel()
        self.opacity_label.setMinimumWidth(42)
        self.opacity_label.setAccessibleName("Saved inactive window opacity")
        self.opacity_label.setText(f"{self._idle_opacity}% idle")
        self.opacity_hint = QLabel("Inactive opacity")
        self.opacity_hint.setObjectName("opacitySettingsTitle")
        if not self._supports_window_opacity:
            self.opacity_hint.setText("Opacity is unavailable on this Wayland session")
            self.opacity_slider.setEnabled(False)
        opacity_panel = QWidget()
        opacity_layout = QVBoxLayout(opacity_panel)
        opacity_layout.setContentsMargins(10, 8, 10, 8)
        opacity_layout.setSpacing(6)
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(self.opacity_hint, 1)
        opacity_row.addWidget(self.opacity_label)
        opacity_layout.addLayout(opacity_row)
        opacity_layout.addWidget(self.opacity_slider)
        self.opacity_menu = QMenu(self)
        self.opacity_menu.setAccessibleName("Desk opacity settings")
        opacity_action = QWidgetAction(self.opacity_menu)
        opacity_action.setDefaultWidget(opacity_panel)
        self.opacity_menu.addAction(opacity_action)
        self.opacity_menu.aboutToShow.connect(lambda: self._set_window_in_use(True))
        self.opacity_menu.aboutToHide.connect(lambda: QTimer.singleShot(0, self._sync_window_activity))
        if self._supports_window_opacity:
            self.set_opacity(self.opacity_slider.value())
        self._apply_expanded_state()
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        else:
            self.resize(400, 500)
        self._setup_tray()
        self.refresh_recent_items()
        self.refresh_messages()
        self._presence_timer = QTimer(self)
        self._presence_timer.setInterval(5_000)
        self._presence_timer.timeout.connect(self.refresh_phone_status)
        self._presence_timer.timeout.connect(self._refresh_open_messages)
        self._presence_timer.start()
        self.refresh_phone_status()
        if self.store.database.list_devices():
            self.settings.sync()
            saved_phone_host = self.settings.value("phone/lan_host", "", type=str)
            if not isinstance(saved_phone_host, str):
                saved_phone_host = ""
            if saved_phone_host:
                QTimer.singleShot(
                    0,
                    lambda host=saved_phone_host: self._restore_phone_server(host),
                )

    def _copy_managed_item_for_drag(self, item_id: str, destination: Path) -> None:
        with self.store.open_file(item_id) as source, destination.open("xb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)

    def _setting_bool(self, key: str, default: bool) -> bool:
        value = self.settings.value(key, default)
        if isinstance(value, str):
            return value.casefold() in {"true", "1", "yes"}
        return bool(value)

    def _setting_int(self, key: str, default: int, minimum: int, maximum: int) -> int:
        try:
            value = self.settings.value(key, default, type=int)
        except (TypeError, ValueError):
            value = default
        if not isinstance(value, int):
            value = default
        return max(minimum, min(maximum, value))

    def refresh_phone_status(self) -> None:
        try:
            online = any(
                is_device_online(device.last_seen_at)
                for device in self.store.database.list_devices()
            )
        except (OSError, sqlite3.Error):
            self.phone_status_label.setText("Phone status unavailable")
            self.phone_status_label.setStyleSheet(f"color: {self._offline_color};")
            return
        self.phone_status_label.setText("Phone online" if online else "Phone offline")
        color = self._online_color if online else self._offline_color
        self.phone_status_label.setStyleSheet(f"color: {color};")

    def pair_phone(self) -> None:
        saved_host = self.settings.value("phone/lan_host", "", type=str)
        if not isinstance(saved_host, str):
            saved_host = ""
        default_host = saved_host or default_private_lan_address()
        host, accepted = QInputDialog.getText(
            self,
            "Pair phone",
            "This computer's private LAN IP address:",
            QLineEdit.EchoMode.Normal,
            default_host,
        )
        if not accepted:
            return
        try:
            host = validate_private_lan_address(host)
            self.status_label.setText("Starting secure phone connection…")
            QApplication.processEvents()
            session = self._embedded_api_server.create_pairing_session(host)
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            self.status_label.setText("Phone pairing unavailable")
            QMessageBox.warning(self, "Phone pairing", str(error))
            return
        self.settings.setValue("phone/lan_host", host)
        self.settings.sync()
        self.status_label.setText("Scan the pairing QR with Desk Inbox")
        PairingDialog(session, self).exec()

    def _restore_phone_server(self, host: str) -> None:
        try:
            self._embedded_api_server.start(validate_private_lan_address(host))
        except (OSError, RuntimeError, ValueError):
            self.status_label.setText("Phone connection unavailable")

    def stop_embedded_api_server(self) -> None:
        self._embedded_api_server.stop()

    def _apply_expanded_state(self) -> None:
        self.drop_label.setVisible(self._expanded)
        self.compact_hint.setVisible(not self._expanded)
        self.paste_button.setVisible(True)
        self.choose_button.setVisible(self._expanded)
        self.pair_phone_button.setVisible(self._expanded)
        self.recent_label.setVisible(self._expanded)
        self.data_stack.setVisible(self._expanded)
        self.messages_button.setVisible(self._expanded)
        self.clear_all_button.setVisible(
            self._expanded and not self._showing_messages and self.recent_list.count() > 0
        )
        self.settings_button.setVisible(True)
        self.expand_button.setText("−" if self._expanded else "+")
        self.expand_button.setToolTip("Collapse" if self._expanded else "Expand")
        if self._expanded:
            self.setMinimumSize(340, 270)
        else:
            self.setMinimumSize(250, 100)

    def toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self.settings.setValue("expanded", self._expanded)
        self._apply_expanded_state()
        self.resize(400, 500) if self._expanded else self.resize(320, 104)

    def set_opacity(self, value: int) -> None:
        if not self._supports_window_opacity:
            return
        value = max(30, min(100, int(value)))
        self._idle_opacity = value
        self.opacity_label.setText(f"{value}% idle")
        self.settings.setValue("opacity", value)
        self._apply_window_opacity()

    def _apply_window_opacity(self) -> None:
        if self._supports_window_opacity:
            opacity = 1.0 if self._window_in_use else self._idle_opacity / 100
            self.setWindowOpacity(opacity)

    def _set_window_in_use(self, active: bool) -> None:
        self._window_in_use = active
        self._apply_window_opacity()

    def _sync_window_activity(self) -> None:
        self._set_window_in_use(self.isActiveWindow() or self.opacity_menu.isVisible())

    def _show_opacity_settings(self) -> None:
        position = self.settings_button.mapToGlobal(self.settings_button.rect().bottomLeft())
        self.opacity_menu.popup(position)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.ActivationChange, QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
            self._sync_window_activity()

    def refresh_recent_items(self) -> None:
        self.recent_list.clear()
        for item in self.store.list_items(limit=20):
            entry = QListWidgetItem()
            entry.setData(Qt.ItemDataRole.AccessibleTextRole, item.name)
            entry.setData(Qt.ItemDataRole.UserRole, item.id)
            try:
                source_path = self.store.open_path(item.id)
            except InvalidFileError:
                continue
            row = ManagedFileDragRow(self.recent_list, entry, self.recent_list)
            row.setToolTip("Drag to copy this file from Desk")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 4, 4, 4)
            row_layout.setSpacing(8)
            name_label = QLabel(item.name)
            name_label.setTextFormat(Qt.TextFormat.PlainText)
            name_label.setToolTip("Drag to copy this file from Desk")
            name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            remove_button = QToolButton(row)
            remove_button.setObjectName("removeItemButton")
            remove_button.setText("×")
            remove_button.setToolTip("Remove this file from Desk")
            remove_button.setAccessibleName(f"Remove {item.name} from Desk")
            remove_button.clicked.connect(lambda _checked=False, item_id=item.id: self.remove_item(item_id))
            row_layout.addWidget(name_label, 1)
            row_layout.addWidget(remove_button)
            row.setMinimumHeight(40)
            entry.setSizeHint(row.sizeHint())
            self.recent_list.addItem(entry)
            self.recent_list.setItemWidget(entry, row)
        self.clear_all_button.setVisible(
            self._expanded and not self._showing_messages and self.recent_list.count() > 0
        )

    def toggle_messages_view(self) -> None:
        self._showing_messages = not self._showing_messages
        self.data_stack.setCurrentWidget(self.message_page if self._showing_messages else self.recent_list)
        self.recent_label.setText("Messages" if self._showing_messages else "Recent files")
        self.messages_button.setText("Files" if self._showing_messages else "Messages")
        self.messages_button.setAccessibleName(
            "Show recent files" if self._showing_messages else "Show Desk messages"
        )
        self.clear_all_button.setVisible(
            self._expanded and not self._showing_messages and self.recent_list.count() > 0
        )
        if self._showing_messages:
            self.refresh_messages()

    def refresh_messages(self) -> None:
        messages = self.message_service.list_messages(limit=30)
        identifiers = tuple(message.id for message in messages)
        self.messages_placeholder.setVisible(not messages)
        if identifiers == self._message_ids:
            return
        self._message_ids = identifiers
        self.messages_list.clear()
        for message in reversed(messages):
            entry = QListWidgetItem()
            entry.setData(Qt.ItemDataRole.UserRole, message.id)
            row = QWidget(self.messages_list)
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(10, 7, 10, 7)
            row_layout.setSpacing(2)
            sender_label = QLabel("You" if message.sender == "desk" else "Phone")
            sender_label.setObjectName("compactDropHint")
            text_label = QLabel(message.text)
            text_label.setTextFormat(Qt.TextFormat.PlainText)
            text_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            text_label.setWordWrap(True)
            row_layout.addWidget(sender_label)
            row_layout.addWidget(text_label)
            entry.setSizeHint(row.sizeHint())
            self.messages_list.addItem(entry)
            self.messages_list.setItemWidget(entry, row)
        self.messages_list.scrollToBottom()

    def _refresh_open_messages(self) -> None:
        if self._showing_messages:
            self.refresh_messages()

    def send_message(self) -> None:
        text = self.message_input.text()
        if not text.strip():
            return
        try:
            self.message_service.create_message(text, sender="desk")
        except InvalidMessageError as error:
            self.status_label.setText(str(error))
            return
        self.message_input.clear()
        self.refresh_messages()
        self.status_label.setText("Message sent")

    def remove_item(self, item_id: str) -> None:
        if self._deletion_in_progress:
            return
        if self.store.get_item(item_id) is None:
            self.refresh_recent_items()
            return
        answer = QMessageBox.question(
            self,
            "Remove file?",
            "Remove this file from Desk? The original file stays untouched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._start_delete(lambda: self.store.delete_item(item_id))

    def clear_all_items(self) -> None:
        if self._deletion_in_progress:
            return
        items = self.store.database.all_items()
        if not items:
            self.refresh_recent_items()
            return
        answer = QMessageBox.question(
            self,
            "Remove all files?",
            f"Remove all {len(items)} files from Desk? Original files stay untouched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._start_delete(self.store.delete_all_items)

    def _start_delete(self, task: Callable[[], object]) -> None:
        self._deletion_in_progress = True
        self.clear_all_button.setEnabled(False)
        self.status_label.setText("Removing…")
        worker = ImportWorker(task)
        self._workers.add(worker)
        worker.signals.finished.connect(self._delete_finished)
        worker.signals.failed.connect(self._delete_failed)
        self._threads.start(worker)

    def _delete_finished(self, worker: ImportWorker, result: object) -> None:
        self._workers.discard(worker)
        self._deletion_in_progress = False
        self.refresh_recent_items()
        if isinstance(result, bool):
            self.status_label.setText("File removed." if result else "File could not be removed.")
        elif isinstance(result, int):
            self.status_label.setText(f"Removed {result} file(s).")
        else:
            self.status_label.setText("Removal complete.")

    def _delete_failed(self, worker: ImportWorker, _message: str) -> None:
        self._workers.discard(worker)
        self._deletion_in_progress = False
        self.refresh_recent_items()
        self.status_label.setText("Some files could not be removed.")

    def _start_import(self, task: Callable[[], object]) -> None:
        self.status_label.setText("Importing…")
        worker = ImportWorker(task)
        self._workers.add(worker)
        worker.signals.finished.connect(self._worker_finished)
        worker.signals.failed.connect(self._worker_failed)
        self._threads.start(worker)

    def _worker_finished(self, worker: ImportWorker, result: object) -> None:
        self._workers.discard(worker)
        self._import_finished(result)

    def _worker_failed(self, worker: ImportWorker, message: str) -> None:
        self._workers.discard(worker)
        self._import_failed(message)

    def _import_finished(self, result: object) -> None:
        items, errors = result if isinstance(result, tuple) and len(result) == 2 else (result, [])
        imported = items if isinstance(items, list) else []
        failures = errors if isinstance(errors, list) else []
        self.refresh_recent_items()
        if imported and failures:
            self.status_label.setText(
                f"Imported {len(imported)} file(s); {len(failures)} item(s) could not be imported.")
        elif imported:
            self.status_label.setText(f"Imported {len(imported)} file(s) into the Desk inbox.")
        elif failures:
            self.status_label.setText(str(failures[0]))
        else:
            self.status_label.setText("No supported files were selected.")

    def _import_failed(self, message: str) -> None:
        self.refresh_recent_items()
        self.status_label.setText(message)

    def _import_selected_paths(self, paths: list[Path]) -> None:
        def task() -> tuple[list[ManagedItem], list[str]]:
            items: list[ManagedItem] = []
            errors: list[str] = []
            for path in paths:
                try:
                    items.extend(self.importer.import_paths([path]))
                except (InvalidFileError, OSError, ValueError):
                    errors.append("Some selected items could not be imported.")
            return items, errors

        self._start_import(task)

    def choose_files(self) -> None:
        selected, _ = QFileDialog.getOpenFileNames(self, "Choose files to copy into Desk")
        if selected:
            self._import_selected_paths([Path(value) for value in selected])

    def paste_clipboard(self) -> None:
        mime_data = QApplication.clipboard().mimeData()
        if mime_data.hasUrls():
            paths = [Path(url.toLocalFile()) for url in mime_data.urls() if url.isLocalFile()]
            if paths:
                self._import_selected_paths(paths)
                return
            if not mime_data.hasText():
                self.status_label.setText("The clipboard contains no local file URLs.")
                return
        if mime_data.hasImage():
            image = QApplication.clipboard().image().copy()
            filename = f"clipboard-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.png"

            def import_image() -> list[ManagedItem]:
                payload = QByteArray()
                buffer = QBuffer(payload)
                if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
                    raise InvalidFileError("Clipboard image could not be encoded")
                return [self.importer.import_bytes(bytes(payload), filename)]

            self._start_import(import_image)
            return
        if mime_data.hasText():
            text = mime_data.text()
            if len(text.encode("utf-8")) > MAX_MESSAGE_BYTES:
                self.status_label.setText("Clipboard text exceeds the 16 KiB message limit.")
                return
            answer = QMessageBox.question(
                self,
                "Send clipboard text?",
                "Save this clipboard text as a message, not as a file?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                try:
                    self.message_service.create_message(text, sender="desk")
                except InvalidMessageError as error:
                    self.status_label.setText(str(error))
                    return
                self.refresh_messages()
                self.status_label.setText("Message sent")
            return
        self.status_label.setText("Clipboard content is not a supported file or image.")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime_data: QMimeData = event.mimeData()
        if mime_data.hasUrls() and any(url.isLocalFile() for url in mime_data.urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self._import_selected_paths(paths)
        else:
            event.ignore()
            self.status_label.setText("Only local file and folder drops are supported.")

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(self.windowIcon())
        self._tray.setToolTip("Desk file inbox")
        menu = self._tray.contextMenu() or self._new_tray_menu()
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._tray_activated)
        self._tray.show()

    def _new_tray_menu(self):
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        show_action = QAction("Show Desk", menu)
        show_action.triggered.connect(self.showNormal)
        add_action = QAction("Add files…", menu)
        add_action.triggered.connect(self.choose_files)
        paste_action = QAction("Paste", menu)
        paste_action.triggered.connect(self.paste_clipboard)
        hide_action = QAction("Hide Desk", menu)
        hide_action.triggered.connect(self.hide)
        settings_action = QAction("Settings", menu)
        settings_action.triggered.connect(self._show_settings)
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self.quit_application)
        menu.addAction(show_action)
        menu.addAction(add_action)
        menu.addAction(paste_action)
        menu.addAction(hide_action)
        menu.addAction(settings_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        return menu

    def _show_settings(self) -> None:
        self._expanded = True
        self.settings.setValue("expanded", True)
        self._apply_expanded_state()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible():
                self.hide()
            else:
                self.showNormal()

    def quit_application(self) -> None:
        self._quitting = True
        if self._tray is not None:
            self._tray.hide()
        self.close()
        QApplication.quit()

    def _save_geometry(self) -> None:
        self.settings.setValue("geometry", self.saveGeometry())

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._save_geometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._save_geometry()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_geometry()
        self.stop_embedded_api_server()
        self._quitting = True
        if self._tray is not None:
            self._tray.hide()
        event.accept()

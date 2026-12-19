from __future__ import annotations

import time

import segno
from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from desktop.app.api.embedded_server import PairingSession


class PairingDialog(QDialog):
    def __init__(self, session: PairingSession, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pair phone")
        self.setModal(True)
        self.setMinimumWidth(360)
        self._expires_at = time.monotonic() + session.expires_in_seconds

        layout = QVBoxLayout(self)
        self.qr_label = QLabel(self)
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setAccessibleName("Desk phone pairing QR code")
        self.qr_label.setPixmap(self._make_qr_pixmap(session.qr_payload))
        layout.addWidget(self.qr_label)

        self.expiry_label = QLabel(self)
        self.expiry_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.expiry_label)

        fingerprint_label = QLabel(f"SHA-256: {session.certificate_fingerprint}", self)
        fingerprint_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fingerprint_label.setWordWrap(True)
        fingerprint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(fingerprint_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self._expiry_timer = QTimer(self)
        self._expiry_timer.setInterval(500)
        self._expiry_timer.timeout.connect(self._update_expiry)
        self._expiry_timer.start()
        self._update_expiry()

    def _update_expiry(self) -> None:
        remaining = max(0, int(self._expires_at - time.monotonic()))
        if remaining == 0:
            self.qr_label.clear()
            self.expiry_label.setText("Code expired. Close and choose Pair phone for a new code.")
            self._expiry_timer.stop()
        else:
            self.expiry_label.setText(f"Scan with Desk Inbox · expires in {remaining // 60}:{remaining % 60:02d}")

    @staticmethod
    def _make_qr_pixmap(payload: str) -> QPixmap:
        matrix = segno.make_qr(payload).matrix
        border = 4
        scale = 5
        size = (len(matrix) + border * 2) * scale
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.white)
        painter = QPainter(pixmap)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(Qt.GlobalColor.black)
        for row_index, row in enumerate(matrix):
            for column_index, module in enumerate(row):
                if module:
                    x = (column_index + border) * scale
                    y = (row_index + border) * scale
                    painter.drawRect(QRect(x, y, scale, scale))
        painter.end()
        return pixmap
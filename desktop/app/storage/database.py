import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

from desktop.app.storage.models import ManagedItem, MessageRecord, PairedDevice, TransferRecord


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")
            yield connection
        except BaseException:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self.connect() as connection:
            schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if schema_version > 5:
                raise RuntimeError("Desk database schema is newer than this application supports")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    size INTEGER NOT NULL CHECK (size >= 0),
                    mime_type TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS items_created_at_idx
                    ON items(created_at DESC, id);
                CREATE TABLE IF NOT EXISTS devices (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    is_owner INTEGER NOT NULL DEFAULT 0,
                    last_seen_at TEXT
                );
                CREATE TABLE IF NOT EXISTS transfers (
                    id TEXT PRIMARY KEY,
                    item_id TEXT REFERENCES items(id) ON DELETE SET NULL,
                    direction TEXT NOT NULL CHECK (direction IN ('upload', 'download')),
                    name TEXT NOT NULL,
                    size INTEGER NOT NULL CHECK (size >= 0),
                    status TEXT NOT NULL CHECK (status IN ('in_progress', 'completed', 'interrupted')),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS transfers_created_at_idx
                    ON transfers(created_at DESC, id);
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    sender TEXT NOT NULL CHECK (sender IN ('desk', 'phone')),
                    created_at TEXT NOT NULL,
                    CHECK (
                        length(content) > 0
                        AND instr(content, char(0)) = 0
                        AND length(CAST(content AS BLOB)) <= 16384
                    )
                );
                CREATE INDEX IF NOT EXISTS messages_created_at_idx
                    ON messages(created_at DESC, id);
                """
            )
            device_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(devices)").fetchall()
            }
            if "is_owner" not in device_columns:
                connection.execute("ALTER TABLE devices ADD COLUMN is_owner INTEGER NOT NULL DEFAULT 0")
                connection.execute(
                    """UPDATE devices
                       SET is_owner = 1
                       WHERE id = (SELECT id FROM devices ORDER BY created_at ASC, id ASC LIMIT 1)"""
                )
            if "last_seen_at" not in device_columns:
                connection.execute("ALTER TABLE devices ADD COLUMN last_seen_at TEXT")
            connection.execute("PRAGMA user_version = 5")
        self.path.chmod(0o600)

    @staticmethod
    def _item(row: sqlite3.Row) -> ManagedItem:
        return ManagedItem(
            id=row["id"],
            name=row["name"],
            size=row["size"],
            mime_type=row["mime_type"],
            sha256=row["sha256"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _device(row: sqlite3.Row) -> PairedDevice:
        return PairedDevice(
            id=row["id"],
            name=row["name"],
            created_at=row["created_at"],
            token_hash=row["token_hash"],
            is_owner=bool(row["is_owner"]),
            last_seen_at=row["last_seen_at"],
        )

    def insert_item(self, item: ManagedItem, transfer_direction: str | None = None) -> None:
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO items (id, name, size, mime_type, sha256, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (item.id, item.name, item.size, item.mime_type, item.sha256, item.created_at),
            )
            if transfer_direction is not None:
                if transfer_direction != "upload":
                    raise ValueError("Only completed uploads can be recorded with a new item")
                connection.execute(
                    """INSERT INTO transfers
                           (id, item_id, direction, name, size, status, created_at)
                       VALUES (?, ?, ?, ?, ?, 'completed', ?)""",
                    (uuid.uuid4().hex, item.id, transfer_direction, item.name, item.size, item.created_at),
                )

    def get_item(self, item_id: str) -> ManagedItem | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return self._item(row) if row else None

    def list_items(self, limit: int = 50, offset: int = 0, search: str | None = None) -> list[ManagedItem]:
        query = "SELECT * FROM items"
        parameters: list[object] = []
        if search:
            query += " WHERE instr(lower(name), lower(?)) > 0"
            parameters.append(search)
        query += " ORDER BY created_at DESC, id LIMIT ? OFFSET ?"
        parameters.extend((limit, offset))
        with self.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._item(row) for row in rows]

    def all_items(self) -> list[ManagedItem]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM items").fetchall()
        return [self._item(row) for row in rows]

    def delete_item(self, item_id: str) -> bool:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM items WHERE id = ?", (item_id,))
            return cursor.rowcount > 0

    def add_device(self, device: PairedDevice) -> PairedDevice:
        last_seen_at = device.last_seen_at or device.created_at
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            is_owner = connection.execute("SELECT NOT EXISTS(SELECT 1 FROM devices)").fetchone()[0]
            connection.execute(
                "INSERT INTO devices (id, name, created_at, token_hash, is_owner, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    device.id,
                    device.name,
                    device.created_at,
                    device.token_hash,
                    int(is_owner),
                    last_seen_at,
                ),
            )
        return PairedDevice(
            id=device.id,
            name=device.name,
            created_at=device.created_at,
            token_hash=device.token_hash,
            is_owner=bool(is_owner),
            last_seen_at=last_seen_at,
        )

    def get_device_by_token_hash(self, token_hash: str) -> PairedDevice | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM devices WHERE token_hash = ?", (token_hash,)
            ).fetchone()
        return self._device(row) if row else None

    def list_devices(self) -> list[PairedDevice]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM devices ORDER BY created_at DESC, id").fetchall()
        return [self._device(row) for row in rows]

    def touch_device(self, device_id: str, last_seen_at: str | None = None) -> str | None:
        timestamp = last_seen_at or datetime.now(UTC).isoformat()
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE devices SET last_seen_at = ? WHERE id = ?",
                (timestamp, device_id),
            )
        return timestamp if cursor.rowcount else None

    def delete_device(self, device_id: str) -> bool:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM devices WHERE id = ?", (device_id,))
            return cursor.rowcount > 0

    @staticmethod
    def _transfer(row: sqlite3.Row) -> TransferRecord:
        return TransferRecord(
            id=row["id"],
            direction=row["direction"],
            item_id=row["item_id"],
            name=row["name"],
            size=row["size"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def create_download_transfer(self, item: ManagedItem) -> str:
        transfer_id = uuid.uuid4().hex
        created_at = datetime.now(UTC).isoformat()
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO transfers
                       (id, item_id, direction, name, size, status, created_at)
                   VALUES (?, ?, 'download', ?, ?, 'in_progress', ?)""",
                (transfer_id, item.id, item.name, item.size, created_at),
            )
        return transfer_id

    def finish_transfer(self, transfer_id: str, status: str) -> None:
        if status not in {"completed", "interrupted"}:
            raise ValueError("Invalid terminal transfer status")
        with self.connect() as connection:
            connection.execute(
                "UPDATE transfers SET status = ? WHERE id = ? AND status = 'in_progress'",
                (status, transfer_id),
            )

    def list_transfers(self, limit: int = 50, offset: int = 0) -> list[TransferRecord]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM transfers ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._transfer(row) for row in rows]

    @staticmethod
    def _message(row: sqlite3.Row) -> MessageRecord:
        return MessageRecord(
            id=row["id"],
            text=row["content"],
            sender=row["sender"],
            created_at=row["created_at"],
        )

    def add_message(self, text: str, sender: str = "desk", created_at: str | None = None) -> MessageRecord:
        if sender not in {"desk", "phone"}:
            raise ValueError("Invalid message sender")
        message = MessageRecord(
            id=uuid.uuid4().hex,
            text=text,
            sender=sender,
            created_at=created_at or datetime.now(UTC).isoformat(),
        )
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO messages (id, content, sender, created_at) VALUES (?, ?, ?, ?)",
                (message.id, message.text, message.sender, message.created_at),
            )
        return message

    def list_messages(self, limit: int = 100, offset: int = 0) -> list[MessageRecord]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid message pagination")
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM messages ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._message(row) for row in rows]

    def delete_message(self, message_id: str) -> bool:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM messages WHERE id = ?", (message_id,))
            return cursor.rowcount > 0

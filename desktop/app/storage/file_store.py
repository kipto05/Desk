import hashlib
import mimetypes
import os
import re
import stat
import tempfile
import threading
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Iterable, Iterator

from desktop.app.storage.database import Database
from desktop.app.storage.models import ManagedItem

_ITEM_ID = re.compile(r"^[0-9a-f]{32}$")


class InvalidFileError(ValueError):
    pass


class FileTooLargeError(ValueError):
    pass


def sanitize_display_name(name: str) -> str:
    name = unicodedata.normalize("NFC", str(name)).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(character for character in name if unicodedata.category(character)[0] != "C")
    name = name.strip()
    if name in {"", ".", ".."}:
        name = "unnamed-file"
    encoded = name.encode("utf-8")
    if len(encoded) > 255:
        encoded = encoded[:255]
        while True:
            try:
                name = encoded.decode("utf-8")
                break
            except UnicodeDecodeError:
                encoded = encoded[:-1]
    return name or "unnamed-file"


class FileStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.files_dir = self.root / "files"
        self.temp_dir = self.root / "temp"
        self.database_dir = self.root / "database"
        self.database_path = self.database_dir / "desk.sqlite3"
        for directory in (self.root, self.files_dir, self.temp_dir, self.database_dir):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        for directory in (self.files_dir, self.temp_dir, self.database_dir):
            self._require_managed_directory(directory)
            directory.chmod(0o700)
        self.database = Database(self.database_path)
        self._lock = threading.RLock()
        self._reconcile()

    def new_staging_file(self) -> Path:
        self._require_managed_directory(self.temp_dir)
        descriptor, name = tempfile.mkstemp(prefix="import-", suffix=".part", dir=self.temp_dir)
        os.close(descriptor)
        return Path(name)

    def _require_managed_directory(self, directory: Path) -> Path:
        try:
            root = self.root.resolve(strict=True)
            resolved = directory.resolve(strict=True)
        except OSError as error:
            raise InvalidFileError("Managed storage directory is unavailable") from error
        if (
            self.root.is_symlink()
            or root != self.root
            or directory.is_symlink()
            or not resolved.is_relative_to(root)
        ):
            raise InvalidFileError("Managed storage directory is outside its configured root")
        return resolved

    def import_chunks(
            self,
            chunks: Iterable[bytes],
            display_name: str,
            max_size: int = 2 * 1024 * 1024 * 1024,
    ) -> ManagedItem:
        staged = self.new_staging_file()
        size = 0
        try:
            with staged.open("wb") as destination:
                for chunk in chunks:
                    if not isinstance(chunk, bytes):
                        raise InvalidFileError("File data must be bytes")
                    size += len(chunk)
                    if size > max_size:
                        raise FileTooLargeError("File exceeds the configured size limit")
                    destination.write(chunk)
                destination.flush()
                os.fsync(destination.fileno())
            return self.publish_staged_file(staged, display_name, max_size)
        finally:
            staged.unlink(missing_ok=True)

    def publish_staged_file(
            self,
            staged: Path,
            display_name: str,
            max_size: int = 2 * 1024 * 1024 * 1024,
            transfer_direction: str | None = None,
    ) -> ManagedItem:
        staged = Path(staged)
        temporary_root = self._require_managed_directory(self.temp_dir)
        managed_root = self._require_managed_directory(self.files_dir)
        if staged.parent.resolve() != temporary_root or not staged.name.startswith(
                "import-") or not staged.name.endswith(".part"):
            raise InvalidFileError("Staged file is outside the managed temporary directory")
        try:
            staged_stat = staged.lstat()
        except OSError as error:
            raise InvalidFileError("Staged file is unavailable") from error
        if not stat.S_ISREG(staged_stat.st_mode):
            raise InvalidFileError("Staged input is not a regular file")
        if staged_stat.st_size > max_size:
            raise FileTooLargeError("File exceeds the configured size limit")

        name = sanitize_display_name(display_name)
        digest = hashlib.sha256()
        with staged.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        item = ManagedItem(
            id=uuid.uuid4().hex,
            name=name,
            size=staged_stat.st_size,
            mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
            sha256=digest.hexdigest(),
            created_at=datetime.now(UTC).isoformat(),
        )
        destination = self.files_dir / item.id
        with self._lock:
            if (
                self._require_managed_directory(self.temp_dir) != temporary_root
                or self._require_managed_directory(self.files_dir) != managed_root
            ):
                raise InvalidFileError("Managed storage directory changed during import")
            os.replace(staged, destination)
            try:
                self.database.insert_item(item, transfer_direction)
            except Exception:
                destination.unlink(missing_ok=True)
                raise
        return item

    def get_item(self, item_id: str) -> ManagedItem | None:
        if not _ITEM_ID.fullmatch(item_id):
            return None
        return self.database.get_item(item_id)

    def list_items(self, limit: int = 50, offset: int = 0, search: str | None = None) -> list[ManagedItem]:
        return self.database.list_items(limit=max(1, min(limit, 1000)), offset=max(0, offset), search=search)

    def open_path(self, item_id: str) -> Path:
        if not _ITEM_ID.fullmatch(item_id):
            raise InvalidFileError("Invalid managed file ID")
        path = self.files_dir / item_id
        try:
            path_stat = path.lstat()
            resolved = path.resolve(strict=True)
        except OSError as error:
            raise InvalidFileError("Managed file is unavailable") from error
        managed_root = self._require_managed_directory(self.files_dir)
        if not stat.S_ISREG(path_stat.st_mode) or not resolved.is_relative_to(managed_root):
            raise InvalidFileError("Managed file is unavailable")
        return path

    @contextmanager
    def open_file(self, item_id: str) -> Iterator[IO[bytes]]:
        path = self.open_path(item_id)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags)
        except OSError as error:
            raise InvalidFileError("Managed file is unavailable") from error
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise InvalidFileError("Managed file is unavailable")
            with os.fdopen(descriptor, "rb") as source:
                descriptor = -1
                yield source
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def delete_item(self, item_id: str) -> bool:
        if not _ITEM_ID.fullmatch(item_id):
            return False
        with self._lock:
            item = self.database.get_item(item_id)
            if item is None:
                return False
            try:
                source = self.open_path(item_id)
            except InvalidFileError:
                return False
            self._require_managed_directory(self.temp_dir)
            staged_delete = self.temp_dir / f"delete-{item_id}-{uuid.uuid4().hex}.pending"
            os.replace(source, staged_delete)
            try:
                deleted = self.database.delete_item(item_id)
            except Exception:
                os.replace(staged_delete, source)
                raise
            if not deleted:
                os.replace(staged_delete, source)
                return False
            staged_delete.unlink(missing_ok=True)
            return True

    def delete_all_items(self) -> int:
        deleted = 0
        for item in self.database.all_items():
            if self.delete_item(item.id):
                deleted += 1
            elif self.database.get_item(item.id) is not None:
                raise InvalidFileError("One or more managed files could not be removed")
        return deleted

    def _reconcile(self) -> None:
        self._require_managed_directory(self.files_dir)
        self._require_managed_directory(self.temp_dir)
        known = {item.id for item in self.database.all_items()}
        for entry in self.temp_dir.iterdir():
            if entry.is_symlink() or not entry.is_file():
                continue
            match = re.fullmatch(r"delete-([0-9a-f]{32})-[0-9a-f]{32}\.pending", entry.name)
            if match:
                item_id = match.group(1)
                destination = self.files_dir / item_id
                if item_id in known and not destination.exists():
                    os.replace(entry, destination)
                else:
                    entry.unlink(missing_ok=True)
            elif entry.name.startswith("import-") and entry.name.endswith(".part"):
                entry.unlink(missing_ok=True)

        for item in self.database.all_items():
            try:
                self.open_path(item.id)
            except InvalidFileError:
                self.database.delete_item(item.id)

        known = {item.id for item in self.database.all_items()}
        for entry in self.files_dir.iterdir():
            if entry.is_symlink() or not stat.S_ISREG(entry.lstat().st_mode):
                continue
            if _ITEM_ID.fullmatch(entry.name) and entry.name not in known:
                entry.unlink(missing_ok=True)

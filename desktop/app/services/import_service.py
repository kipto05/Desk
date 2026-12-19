import os
import stat
from collections.abc import AsyncIterable, Iterable
from pathlib import Path

import anyio

from desktop.app.storage.file_store import FileStore, FileTooLargeError, InvalidFileError
from desktop.app.storage.models import ManagedItem


class ImportService:
    def __init__(self, store: FileStore, max_file_size: int = 2 * 1024 * 1024 * 1024) -> None:
        self.store = store
        self.max_file_size = max_file_size

    def import_file(self, source: Path) -> ManagedItem:
        source = Path(source).expanduser()
        try:
            source_stat = source.lstat()
        except OSError as error:
            raise InvalidFileError("Selected file is unavailable") from error
        if not stat.S_ISREG(source_stat.st_mode):
            raise InvalidFileError("Selected input is not a regular file")

        def chunks() -> Iterable[bytes]:
            try:
                descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            except OSError as error:
                raise InvalidFileError("Selected file is unavailable") from error
            with os.fdopen(descriptor, "rb") as file:
                if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    raise InvalidFileError("Selected input is not a regular file")
                yield from iter(lambda: file.read(1024 * 1024), b"")

        return self.store.import_chunks(chunks(), source.name, self.max_file_size)

    def import_bytes(self, content: bytes, display_name: str) -> ManagedItem:
        return self.store.import_chunks((content,), display_name, self.max_file_size)

    def import_paths(self, paths: Iterable[Path]) -> list[ManagedItem]:
        imported: list[ManagedItem] = []
        for selected in paths:
            path = Path(selected).expanduser()
            try:
                path_stat = path.lstat()
            except OSError as error:
                raise InvalidFileError("Selected input is unavailable") from error
            if stat.S_ISLNK(path_stat.st_mode):
                raise InvalidFileError("Symbolic links are not imported")
            if stat.S_ISREG(path_stat.st_mode):
                imported.append(self.import_file(path))
                continue
            if stat.S_ISDIR(path_stat.st_mode):
                for current, directories, filenames in os.walk(path, followlinks=False):
                    current_path = Path(current)
                    directories[:] = sorted(
                        directory
                        for directory in directories
                        if not (current_path / directory).is_symlink()
                    )
                    for filename in sorted(filenames):
                        file_path = current_path / filename
                        try:
                            file_stat = file_path.lstat()
                        except OSError:
                            continue
                        if stat.S_ISREG(file_stat.st_mode):
                            imported.append(self.import_file(file_path))
                continue
            raise InvalidFileError("Only regular files and folders can be imported")
        return imported

    async def import_async_chunks(
            self,
            chunks: AsyncIterable[bytes],
            display_name: str,
            max_size: int | None = None,
            transfer_direction: str | None = None,
    ) -> ManagedItem:
        limit = self.max_file_size if max_size is None else min(max_size, self.max_file_size)
        staged = self.store.new_staging_file()
        size = 0
        try:
            with staged.open("wb") as destination:
                async for chunk in chunks:
                    if not isinstance(chunk, bytes):
                        raise InvalidFileError("File data must be bytes")
                    size += len(chunk)
                    if size > limit:
                        raise FileTooLargeError("File exceeds the configured size limit")
                    await anyio.to_thread.run_sync(destination.write, chunk)
                await anyio.to_thread.run_sync(destination.flush)
                await anyio.to_thread.run_sync(os.fsync, destination.fileno())
            return await anyio.to_thread.run_sync(
                self.store.publish_staged_file, staged, display_name, limit, transfer_direction
            )
        finally:
            await anyio.to_thread.run_sync(lambda: staged.unlink(missing_ok=True))

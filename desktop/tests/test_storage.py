import asyncio
import sqlite3
from pathlib import Path

import pytest

from desktop.app.services.import_service import ImportService
from desktop.app.storage.database import Database
from desktop.app.storage.file_store import FileStore, FileTooLargeError, InvalidFileError
from desktop.app.storage.models import PairedDevice


def test_import_copies_source_and_persists_metadata(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"Desk inbox content")
    source_before = source.read_bytes()
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)

    item = importer.import_file(source)
    reopened = FileStore(tmp_path / "managed").get_item(item.id)

    assert reopened == item
    assert item.name == "source.txt"
    assert item.size == len(source_before)
    assert store.open_path(item.id).read_bytes() == source_before
    assert source.read_bytes() == source_before
    assert item.sha256


def test_duplicate_names_get_distinct_managed_ids(tmp_path: Path) -> None:
    first = tmp_path / "one" / "report.txt"
    second = tmp_path / "two" / "report.txt"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)

    first_item = importer.import_file(first)
    second_item = importer.import_file(second)

    assert first_item.name == second_item.name == "report.txt"
    assert first_item.id != second_item.id
    assert store.open_path(first_item.id).read_text(encoding="utf-8") == "first"
    assert store.open_path(second_item.id).read_text(encoding="utf-8") == "second"


def test_unsafe_display_name_is_reduced_to_a_basename(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")

    item = store.import_chunks([b"safe"], "../../private\\report.txt")

    assert item.name == "report.txt"
    assert store.open_path(item.id).read_bytes() == b"safe"


def test_oversized_or_invalid_inputs_do_not_create_recent_items(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store, max_file_size=4)

    with pytest.raises(FileTooLargeError):
        importer.import_bytes(b"12345", "large.bin")
    with pytest.raises(InvalidFileError):
        importer.import_file(tmp_path / "missing.txt")

    assert store.list_items() == []
    assert list(store.temp_dir.iterdir()) == []
    assert list(store.files_dir.iterdir()) == []


def test_oversized_streamed_upload_is_removed_before_publish(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store, max_file_size=4)

    async def chunks():
        yield b"123"
        yield b"45"

    async def import_stream() -> None:
        await importer.import_async_chunks(chunks(), "large.bin")

    with pytest.raises(FileTooLargeError):
        asyncio.run(import_stream())

    assert store.list_items() == []
    assert list(store.temp_dir.iterdir()) == []
    assert list(store.files_dir.iterdir()) == []


def test_symlink_sources_are_not_followed(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("outside", encoding="utf-8")
    link = tmp_path / "linked.txt"
    link.symlink_to(source)
    importer = ImportService(FileStore(tmp_path / "managed"))

    with pytest.raises(InvalidFileError):
        importer.import_file(link)


def test_managed_reads_reject_malformed_ids_and_symlinks(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    item = store.import_chunks([b"inside"], "inside.txt")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    store.open_path(item.id).unlink()
    (store.files_dir / item.id).symlink_to(outside)

    with pytest.raises(InvalidFileError):
        store.open_path("../outside.txt")
    with pytest.raises(InvalidFileError):
        store.open_path(item.id)

    assert outside.read_text(encoding="utf-8") == "outside"


def test_storage_rejects_symlinked_directory_outside_managed_root(tmp_path: Path) -> None:
    root = tmp_path / "managed"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "files").symlink_to(outside, target_is_directory=True)

    with pytest.raises(InvalidFileError, match="outside its configured root"):
        FileStore(root)

    assert list(outside.iterdir()) == []


def test_managed_reads_reject_files_directory_swapped_to_symlink(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    item = store.import_chunks([b"managed"], "inside.txt")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / item.id).write_bytes(b"outside")
    original_directory = store.root / "files-original"
    store.files_dir.rename(original_directory)
    store.files_dir.symlink_to(outside, target_is_directory=True)

    with pytest.raises(InvalidFileError, match="outside its configured root"):
        store.open_path(item.id)

    assert (outside / item.id).read_bytes() == b"outside"


def test_importing_a_folder_copies_regular_files_without_following_symlinks(tmp_path: Path) -> None:
    folder = tmp_path / "selected"
    folder.mkdir()
    (folder / "a.txt").write_text("a", encoding="utf-8")
    nested = folder / "nested"
    nested.mkdir()
    (nested / "b.txt").write_text("b", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (folder / "external.txt").symlink_to(outside)
    store = FileStore(tmp_path / "managed")

    imported = ImportService(store).import_paths([folder])

    assert {item.name for item in imported} == {"a.txt", "b.txt"}
    assert {store.open_path(item.id).read_text(encoding="utf-8") for item in imported} == {"a", "b"}
    assert outside.read_text(encoding="utf-8") == "outside"


def test_failed_metadata_commit_removes_published_content(tmp_path: Path, monkeypatch) -> None:
    store = FileStore(tmp_path / "managed")

    def fail_insert(*args, **kwargs):
        raise OSError("database unavailable")

    monkeypatch.setattr(store.database, "insert_item", fail_insert)
    with pytest.raises(OSError, match="database unavailable"):
        store.import_chunks([b"content"], "item.txt")

    assert store.list_items() == []
    assert list(store.files_dir.iterdir()) == []
    assert list(store.temp_dir.iterdir()) == []


def test_database_migrates_existing_devices_and_assigns_one_owner(tmp_path: Path) -> None:
    database_path = tmp_path / "database" / "desk.sqlite3"
    database_path.parent.mkdir()
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """CREATE TABLE devices
               (
                   id         TEXT PRIMARY KEY,
                   name       TEXT NOT NULL,
                   created_at TEXT NOT NULL,
                   token_hash TEXT NOT NULL UNIQUE
               )"""
        )
        connection.execute(
            "INSERT INTO devices (id, name, created_at, token_hash) VALUES (?, ?, ?, ?)",
            ("legacy-device", "Legacy", "2025-01-01T00:00:00Z", "legacy-hash"),
        )
        connection.execute("PRAGMA user_version = 1")

    database = Database(database_path)
    migrated_owner = database.get_device_by_token_hash("legacy-hash")
    new_device = database.add_device(
        PairedDevice("new-device", "New", "2025-01-02T00:00:00Z", "new-hash")
    )

    assert migrated_owner is not None and migrated_owner.is_owner
    assert migrated_owner.last_seen_at is None
    assert not new_device.is_owner
    assert new_device.last_seen_at == new_device.created_at
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 5
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "messages" in tables


def test_interrupted_download_remains_in_transfer_history(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    item = store.import_chunks([b"content"], "download.txt")

    transfer_id = store.database.create_download_transfer(item)
    store.database.finish_transfer(transfer_id, "interrupted")

    transfer = store.database.list_transfers()[0]
    assert transfer.id == transfer_id
    assert transfer.item_id == item.id
    assert transfer.direction == "download"
    assert transfer.status == "interrupted"


def test_delete_all_items_removes_managed_copies_and_preserves_transfer_history(
    tmp_path: Path,
) -> None:
    first_source = tmp_path / "first.txt"
    second_source = tmp_path / "second.txt"
    first_source.write_text("first", encoding="utf-8")
    second_source.write_text("second", encoding="utf-8")
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    first = importer.import_file(first_source)
    second = importer.import_file(second_source)
    transfer_id = store.database.create_download_transfer(first)
    store.database.finish_transfer(transfer_id, "completed")

    deleted = store.delete_all_items()

    assert deleted == 2
    assert store.list_items() == []
    assert list(store.files_dir.iterdir()) == []
    assert first_source.read_text(encoding="utf-8") == "first"
    assert second_source.read_text(encoding="utf-8") == "second"
    transfer = next(record for record in store.database.list_transfers() if record.id == transfer_id)
    assert transfer.item_id is None
    assert transfer.name == first.name

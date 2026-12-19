import pytest

from desktop.app.services.message_service import InvalidMessageError, MessageService
from desktop.app.storage.file_store import FileStore


def test_messages_are_separate_from_managed_files_and_ordered_newest_first(tmp_path) -> None:
    store = FileStore(tmp_path / "managed")
    service = MessageService(store.database)

    first = service.create_message("from desktop")
    second = service.create_message("from phone", sender="phone")

    assert first.sender == "desk"
    assert second.sender == "phone"
    assert len(first.id) == 32
    assert [message.id for message in service.list_messages()] == [second.id, first.id]
    assert store.list_items() == []


def test_message_service_deletes_only_the_requested_message(tmp_path) -> None:
    store = FileStore(tmp_path / "managed")
    service = MessageService(store.database)
    target = service.create_message("remove me")
    remaining = service.create_message("keep me", sender="phone")

    assert service.delete_message(target.id)
    assert not service.delete_message(target.id)
    assert [message.id for message in service.list_messages()] == [remaining.id]


@pytest.mark.parametrize("text", ["", "  \n", "bad\x00text", "x" * (16 * 1024 + 1)])
def test_message_service_rejects_empty_nul_and_oversized_messages(tmp_path, text: str) -> None:
    store = FileStore(tmp_path / "managed")
    service = MessageService(store.database)

    with pytest.raises(InvalidMessageError):
        service.create_message(text)

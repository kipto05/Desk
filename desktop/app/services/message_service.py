from desktop.app.storage.database import Database
from desktop.app.storage.models import MessageRecord


MAX_MESSAGE_BYTES = 16 * 1024


class InvalidMessageError(ValueError):
    pass


class MessageTooLargeError(InvalidMessageError):
    pass


class MessageService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def create_message(self, text: str, sender: str = "desk") -> MessageRecord:
        if not text.strip() or "\x00" in text:
            raise InvalidMessageError("Message must contain non-empty text")
        if len(text.encode("utf-8")) > MAX_MESSAGE_BYTES:
            raise MessageTooLargeError("Message exceeds the 16 KiB limit")
        try:
            return self.database.add_message(text, sender)
        except ValueError as error:
            raise InvalidMessageError("Message could not be stored") from error

    def list_messages(self, limit: int = 100, offset: int = 0) -> list[MessageRecord]:
        return self.database.list_messages(limit, offset)

    def delete_message(self, message_id: str) -> bool:
        return self.database.delete_message(message_id)

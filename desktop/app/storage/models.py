from dataclasses import dataclass


@dataclass(frozen=True)
class ManagedItem:
    id: str
    name: str
    size: int
    mime_type: str
    sha256: str
    created_at: str


@dataclass(frozen=True)
class PairedDevice:
    id: str
    name: str
    created_at: str
    token_hash: str
    is_owner: bool = False
    last_seen_at: str | None = None


@dataclass(frozen=True)
class TransferRecord:
    id: str
    direction: str
    item_id: str | None
    name: str
    size: int
    status: str
    created_at: str


@dataclass(frozen=True)
class MessageRecord:
    id: str
    text: str
    sender: str
    created_at: str

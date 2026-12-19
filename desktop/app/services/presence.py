from __future__ import annotations

from datetime import UTC, datetime


ONLINE_WINDOW_SECONDS = 45


def is_device_online(last_seen_at: str | None, now: datetime | None = None) -> bool:
    if not last_seen_at:
        return False
    try:
        last_seen = datetime.fromisoformat(last_seen_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=UTC)
    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)
    age_seconds = (current_time - last_seen).total_seconds()
    return 0 <= age_seconds < ONLINE_WINDOW_SECONDS
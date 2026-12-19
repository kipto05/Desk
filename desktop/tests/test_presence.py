from datetime import UTC, datetime, timedelta

from desktop.app.services.presence import is_device_online


def test_device_presence_uses_a_bounded_recent_heartbeat_window() -> None:
    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)

    assert not is_device_online(None, now)
    assert is_device_online((now - timedelta(seconds=44)).isoformat(), now)
    assert not is_device_online((now - timedelta(seconds=45)).isoformat(), now)
    assert not is_device_online((now + timedelta(seconds=1)).isoformat(), now)
    assert not is_device_online("not-a-timestamp", now)
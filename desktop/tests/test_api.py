import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from desktop.app.api.app import create_app
from desktop.app.api.auth import PairingManager
from desktop.app.services.import_service import ImportService
from desktop.app.storage.file_store import FileStore


def make_client(tmp_path: Path, **pairing_options):
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    pairing = PairingManager(store.database, **pairing_options)
    client = TestClient(
        create_app(store, importer, pairing, max_upload_size=8),
    )
    return store, importer, pairing, client


def pair(client: TestClient, pairing: PairingManager, name: str = "test device"):
    code = pairing.issue_code()
    response = client.post("/api/v1/pair", json={"code": code, "device_name": name})
    assert response.status_code == 201
    payload = response.json()
    return payload["device_id"], payload["token"]


def test_health_is_public_but_file_listing_requires_a_paired_device(tmp_path: Path) -> None:
    _, _, _, client = make_client(tmp_path)

    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/files").status_code == 401
    assert client.get("/api/v1/transfers").status_code == 401
    assert client.get("/api/v1/files", headers={"Authorization": "Bearer invalid"}).status_code == 401


def test_file_deletion_requires_authentication_and_removes_only_the_managed_item(tmp_path: Path) -> None:
    store, importer, pairing, client = make_client(tmp_path)
    item = importer.import_bytes(b"managed content", "notes.txt")
    path = f"/api/v1/files/{item.id}"

    assert client.delete(path).status_code == 401
    _, token = pair(client, pairing)
    headers = {"Authorization": f"Bearer {token}"}

    assert client.delete(path, headers=headers).status_code == 204
    assert store.get_item(item.id) is None
    assert client.get(path, headers=headers).status_code == 404
    assert client.delete(path, headers=headers).status_code == 404


def test_api_rejects_non_loopback_clients(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    pairing = PairingManager(store.database)
    transport = httpx.ASGITransport(
        app=create_app(store, importer, pairing),
        client=("203.0.113.10", 49152),
    )

    async def request_health() -> int:
        async with httpx.AsyncClient(transport=transport, base_url="http://desk.test") as client:
            response = await client.get("/api/v1/health")
            return response.status_code

    assert asyncio.run(request_health()) == 403


def test_api_accepts_ipv4_mapped_loopback_clients(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    pairing = PairingManager(store.database)
    transport = httpx.ASGITransport(
        app=create_app(store, importer, pairing),
        client=("::ffff:127.0.0.1", 49152),
    )

    async def request_health() -> int:
        async with httpx.AsyncClient(transport=transport, base_url="http://desk.test") as client:
            response = await client.get("/api/v1/health")
            return response.status_code

    assert asyncio.run(request_health()) == 200


def test_remote_api_requires_tls_when_lan_access_is_enabled(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    pairing = PairingManager(store.database)
    transport = httpx.ASGITransport(
        app=create_app(store, importer, pairing, allow_remote=True),
        client=("192.168.1.10", 49152),
    )

    async def request_health(scheme: str) -> int:
        async with httpx.AsyncClient(
            transport=transport,
            base_url=f"{scheme}://desk.test",
        ) as client:
            response = await client.get("/api/v1/health")
            return response.status_code

    assert asyncio.run(request_health("http")) == 403
    assert asyncio.run(request_health("https")) == 200


def test_remote_api_rejects_public_clients_even_with_tls_enabled(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    importer = ImportService(store)
    pairing = PairingManager(store.database)
    transport = httpx.ASGITransport(
        app=create_app(store, importer, pairing, allow_remote=True),
        client=("8.8.8.8", 49152),
    )

    async def request_health() -> int:
        async with httpx.AsyncClient(transport=transport, base_url="https://desk.test") as client:
            response = await client.get("/api/v1/health")
            return response.status_code

    assert asyncio.run(request_health()) == 403


def test_pairing_code_is_single_use_and_token_can_be_revoked(tmp_path: Path) -> None:
    _, _, pairing, client = make_client(tmp_path)
    code = pairing.issue_code()
    response = client.post("/api/v1/pair", json={"code": code, "device_name": "test device"})
    assert response.status_code == 201
    device_id, token = response.json()["device_id"], response.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/devices", headers=headers).status_code == 200

    assert client.get("/api/v1/files", headers=headers).status_code == 200
    replay = client.post("/api/v1/pair", json={"code": code, "device_name": "again"})
    assert replay.status_code == 401
    assert client.delete(f"/api/v1/devices/{device_id}", headers=headers).status_code == 409

    second_device_id, second_token = pair(client, pairing, "secondary")
    assert client.delete(f"/api/v1/devices/{second_device_id}", headers=headers).status_code == 204
    assert client.get("/api/v1/files", headers={"Authorization": f"Bearer {second_token}"}).status_code == 401


def test_text_preview_is_authenticated_bounded_and_not_recorded_as_a_download(tmp_path: Path) -> None:
    store, importer, pairing, client = make_client(tmp_path)
    item = importer.import_bytes("# Notes\nHello, café.\n".encode("utf-8"), "notes.MD")
    _, token = pair(client, pairing)
    path = f"/api/v1/files/{item.id}/preview"

    assert client.get(path).status_code == 401
    response = client.get(path, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.text == "# Notes\nHello, café.\n"
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert store.database.list_transfers() == []


def test_text_preview_rejects_unsupported_large_and_binary_files(tmp_path: Path) -> None:
    store, importer, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)
    headers = {"Authorization": f"Bearer {token}"}
    cases = (
        ("script.py", b"print('not a preview')", 415),
        ("large.txt", b"x" * (256 * 1024 + 1), 413),
        ("binary.md", b"\xff\x00", 415),
    )

    for name, content, status_code in cases:
        item = importer.import_bytes(content, name)
        response = client.get(f"/api/v1/files/{item.id}/preview", headers=headers)
        assert response.status_code == status_code


def test_messages_require_authentication_and_are_not_managed_files(tmp_path: Path) -> None:
    store, _, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)
    headers = {"Authorization": f"Bearer {token}"}
    text = "Here is a note 👋\nwith a second line."

    assert client.get("/api/v1/messages").status_code == 401
    assert client.post("/api/v1/messages", json={"text": text}).status_code == 401
    sent = client.post("/api/v1/messages", headers=headers, json={"text": text})

    assert sent.status_code == 201
    message = sent.json()
    assert message["text"] == text
    assert message["sender"] == "phone"
    assert len(message["id"]) == 32
    received = client.get("/api/v1/messages", headers=headers)
    assert received.status_code == 200
    assert received.json()["items"] == [message]
    assert store.list_items() == []
    assert store.database.list_transfers() == []


def test_message_deletion_requires_auth_and_only_deletes_the_target(tmp_path: Path) -> None:
    store, importer, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)
    headers = {"Authorization": f"Bearer {token}"}
    target = store.database.add_message("remove this message", sender="desk")
    remaining = store.database.add_message("keep this message", sender="phone")
    managed_file = importer.import_bytes(b"keep the managed file", "kept.txt")
    path = f"/api/v1/messages/{target.id}"

    assert client.delete(path).status_code == 401

    response = client.delete(path, headers=headers)

    assert response.status_code == 204
    messages = client.get("/api/v1/messages", headers=headers).json()["items"]
    assert [message["id"] for message in messages] == [remaining.id]
    assert store.database.get_item(managed_file.id) == managed_file
    assert client.delete(path, headers=headers).status_code == 404


def test_message_api_rejects_empty_nul_and_oversized_text(tmp_path: Path) -> None:
    _, _, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)
    headers = {"Authorization": f"Bearer {token}"}

    assert client.post("/api/v1/messages", headers=headers, json={"text": "  "}).status_code == 400
    assert client.post("/api/v1/messages", headers=headers, json={"text": "bad\u0000text"}).status_code == 400
    assert client.post(
        "/api/v1/messages",
        headers=headers,
        json={"text": "😀" * (16 * 1024 // 4 + 1)},
    ).status_code == 413


def test_authenticated_heartbeat_updates_phone_presence_and_expires_to_offline(
    tmp_path: Path,
) -> None:
    store, _, pairing, client = make_client(tmp_path)
    _, owner_token = pair(client, pairing, "desktop owner")
    phone_id, phone_token = pair(client, pairing, "Android phone")
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    phone_headers = {"Authorization": f"Bearer {phone_token}"}

    assert client.post("/api/v1/devices/me/heartbeat").status_code == 401
    stale_time = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    assert store.database.touch_device(phone_id, stale_time) == stale_time
    devices = client.get("/api/v1/devices", headers=owner_headers).json()["devices"]
    phone = next(device for device in devices if device["id"] == phone_id)
    assert phone["online"] is False

    heartbeat = client.post("/api/v1/devices/me/heartbeat", headers=phone_headers)
    assert heartbeat.status_code == 200
    assert heartbeat.json()["device_id"] == phone_id
    assert heartbeat.json()["online"] is True
    devices = client.get("/api/v1/devices", headers=owner_headers).json()["devices"]
    phone = next(device for device in devices if device["id"] == phone_id)
    assert phone["online"] is True


def test_non_owner_cannot_list_or_revoke_paired_devices(tmp_path: Path) -> None:
    _, _, pairing, client = make_client(tmp_path)
    owner_id, owner_token = pair(client, pairing, "owner")
    _, member_token = pair(client, pairing, "member")
    member_headers = {"Authorization": f"Bearer {member_token}"}

    assert client.get("/api/v1/devices", headers=member_headers).status_code == 403
    assert client.delete(
        f"/api/v1/devices/{owner_id}", headers=member_headers
    ).status_code == 403
    assert client.get("/api/v1/files", headers={"Authorization": f"Bearer {owner_token}"}).status_code == 200


def test_authenticated_upload_download_and_delete_share_the_import_service(tmp_path: Path) -> None:
    store, _, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)
    headers = {"Authorization": f"Bearer {token}"}

    uploaded = client.post(
        "/api/v1/files",
        content=b"hello",
        headers={**headers, "X-Desk-Filename": "../../greeting.txt", "Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 201
    item = uploaded.json()
    assert item["name"] == "greeting.txt"
    assert "path" not in item
    assert store.open_path(item["id"]).read_bytes() == b"hello"

    assert client.get(f"/api/v1/files/{item['id']}", headers=headers).json()["id"] == item["id"]
    downloaded = client.get(f"/api/v1/files/{item['id']}/download", headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content == b"hello"
    transfers = client.get("/api/v1/transfers", headers=headers).json()["transfers"]
    assert {(transfer["direction"], transfer["status"]) for transfer in transfers} == {
        ("upload", "completed"),
        ("download", "completed"),
    }
    assert client.delete(f"/api/v1/files/{item['id']}", headers=headers).status_code == 204
    assert store.list_items() == []
    remaining = client.get("/api/v1/transfers", headers=headers).json()["transfers"]
    assert all(transfer["file_id"] is None for transfer in remaining)


def test_upload_size_limit_rejects_content_without_publishing(tmp_path: Path) -> None:
    store, _, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)

    response = client.post(
        "/api/v1/files",
        content=b"123456789",
        headers={"Authorization": f"Bearer {token}", "X-Desk-Filename": "too-big.bin"},
    )

    assert response.status_code == 413
    assert store.list_items() == []
    assert list(store.files_dir.iterdir()) == []
    assert list(store.temp_dir.iterdir()) == []
    assert store.database.list_transfers() == []


def test_pairing_code_expires_and_attempts_are_rate_limited(tmp_path: Path) -> None:
    clock = [0.0]
    _, _, pairing, client = make_client(
        tmp_path,
        code_ttl_seconds=5,
        attempt_limit=2,
        clock=lambda: clock[0],
    )
    code = pairing.issue_code()
    assert client.post("/api/v1/pair", json={"code": "wrong-code", "device_name": "test"}).status_code == 401
    assert client.post("/api/v1/pair", json={"code": "wrong-code", "device_name": "test"}).status_code == 401
    assert client.post("/api/v1/pair", json={"code": "wrong-code", "device_name": "test"}).status_code == 429
    clock[0] = 6.0
    assert client.post("/api/v1/pair", json={"code": code, "device_name": "test"}).status_code == 429


def test_expired_code_is_not_accepted_after_rate_window(tmp_path: Path) -> None:
    clock = [0.0]
    _, _, pairing, client = make_client(
        tmp_path,
        code_ttl_seconds=5,
        attempt_limit=5,
        attempt_window_seconds=2,
        clock=lambda: clock[0],
    )
    code = pairing.issue_code()
    clock[0] = 6.0

    assert client.post("/api/v1/pair", json={"code": code, "device_name": "test"}).status_code == 401


def test_invalid_file_id_never_reads_outside_managed_root(tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("private", encoding="utf-8")
    _, _, pairing, client = make_client(tmp_path)
    _, token = pair(client, pairing)

    response = client.get("/api/v1/files/not-a-valid-id/download", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 404
    assert outside.read_text(encoding="utf-8") == "private"


def test_interrupted_async_upload_leaves_no_partial_item(tmp_path: Path) -> None:
    store, importer, _, _ = make_client(tmp_path)

    async def broken_chunks():
        yield b"partial"
        raise ConnectionError("client disconnected")

    try:
        asyncio.run(importer.import_async_chunks(broken_chunks(), "interrupted.bin", max_size=100))
    except ConnectionError:
        pass
    else:
        raise AssertionError("the interrupted stream should be propagated")

    assert store.list_items() == []
    assert list(store.files_dir.iterdir()) == []
    assert list(store.temp_dir.iterdir()) == []

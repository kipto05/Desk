from __future__ import annotations

import json
from pathlib import Path
import ssl

import httpx
import pytest

from desktop.app.api.embedded_server import EmbeddedApiServer
from desktop.app.services.import_service import ImportService
from desktop.app.storage.file_store import FileStore


def test_embedded_server_shows_pairing_payload_and_serves_pinned_https(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    server = EmbeddedApiServer(store, ImportService(store), port=0)

    try:
        session = server.create_pairing_session("127.0.0.1")
        payload = json.loads(session.qr_payload)
        certificate_path = store.root / "tls" / "server-cert.pem"
        trusted_context = ssl.create_default_context(cafile=str(certificate_path))
        response = httpx.get(
            f"{session.server_url}/api/v1/health",
            verify=trusted_context,
            trust_env=False,
            timeout=2,
        )

        assert payload["server_url"] == session.server_url
        assert payload["certificate_sha256"] == session.certificate_fingerprint
        assert len(payload["pairing_code"]) >= 8
        assert response.status_code == 200
        assert server.is_running
    finally:
        server.stop()

    assert not server.is_running


def test_embedded_server_rejects_public_bind_addresses(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "managed")
    server = EmbeddedApiServer(store, ImportService(store))

    with pytest.raises(ValueError, match="private LAN IP"):
        server.create_pairing_session("8.8.8.8")

    assert not (store.root / "tls").exists()
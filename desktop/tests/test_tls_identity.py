from __future__ import annotations

import json
import ssl
import stat
import threading
import time
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
import uvicorn

from desktop.app.api.app import create_app
from desktop.app.api.auth import PairingManager
from desktop.app.api.pairing_qr import pairing_qr_payload, save_pairing_qr
from desktop.app.api.tls_identity import create_tls_identity
from desktop.app.services.import_service import ImportService
from desktop.app.storage.file_store import FileStore


def test_tls_identity_is_private_persistent_and_bound_to_its_ip(tmp_path: Path) -> None:
    identity_directory = tmp_path / "tls"
    identity = create_tls_identity(identity_directory, "192.168.1.25")
    certificate = x509.load_pem_x509_certificate(identity.certificate_path.read_bytes())
    names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value

    assert identity.fingerprint_sha256 == sha256(
        certificate.public_bytes(serialization.Encoding.DER)
    ).hexdigest()
    assert "192.168.1.25" in {str(address) for address in names.get_values_for_type(x509.IPAddress)}
    assert stat.S_IMODE(identity.private_key_path.stat().st_mode) == 0o600

    persisted_identity = create_tls_identity(identity_directory, "192.168.1.25")
    assert persisted_identity == identity
    with pytest.raises(ValueError, match="different host"):
        create_tls_identity(identity_directory, "192.168.1.26")
    with pytest.raises(ValueError, match="private interface"):
        create_tls_identity(tmp_path / "public-tls", "8.8.8.8")

    rotated_identity = create_tls_identity(identity_directory, "192.168.1.26", rotate=True)
    assert rotated_identity.fingerprint_sha256 != identity.fingerprint_sha256


def test_pairing_qr_contains_tls_pin_and_one_time_code(tmp_path: Path) -> None:
    payload = pairing_qr_payload("https://192.168.1.25:8765", "ab" * 32, "12345678")
    qr_path = tmp_path / "pairing.svg"
    save_pairing_qr(qr_path, "https://192.168.1.25:8765", "ab" * 32, "12345678")

    assert json.loads(payload) == {
        "version": 1,
        "server_url": "https://192.168.1.25:8765",
        "certificate_sha256": "ab" * 32,
        "pairing_code": "12345678",
    }
    assert qr_path.is_file()
    assert "<svg" in qr_path.read_text(encoding="utf-8")


def test_tls_server_accepts_trusted_certificate_and_rejects_untrusted_identity(
    tmp_path: Path,
) -> None:
    identity = create_tls_identity(tmp_path / "tls", "127.0.0.1")
    store = FileStore(tmp_path / "managed")
    app = create_app(store, ImportService(store), PairingManager(store.database))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            ssl_certfile=str(identity.certificate_path),
            ssl_keyfile=str(identity.private_key_path),
            log_level="critical",
            access_log=False,
        )
    )
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    deadline = time.monotonic() + 5
    while not server.started and server_thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)

    try:
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        trusted_context = ssl.create_default_context(cafile=str(identity.certificate_path))
        with httpx.Client(verify=trusted_context, trust_env=False, timeout=2) as client:
            response = client.get(f"https://127.0.0.1:{port}/api/v1/health")
        assert response.status_code == 200

        with httpx.Client(verify=True, trust_env=False, timeout=2) as untrusted_client:
            with pytest.raises(httpx.ConnectError):
                untrusted_client.get(f"https://127.0.0.1:{port}/api/v1/health")
    finally:
        server.should_exit = True
        server_thread.join(timeout=5)
    assert not server_thread.is_alive()
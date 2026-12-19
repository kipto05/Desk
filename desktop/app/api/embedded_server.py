from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import socket
import threading
import time

import uvicorn

from desktop.app.api.app import create_app
from desktop.app.api.auth import PairingManager
from desktop.app.api.pairing_qr import pairing_qr_payload
from desktop.app.api.tls_identity import TlsIdentity, create_tls_identity
from desktop.app.services.import_service import ImportService
from desktop.app.storage.file_store import FileStore


@dataclass(frozen=True)
class PairingSession:
    server_url: str
    certificate_fingerprint: str
    qr_payload: str
    expires_in_seconds: float


def default_private_lan_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            address = ipaddress.ip_address(probe.getsockname()[0])
    except (OSError, ValueError):
        return ""
    if address.is_private and not address.is_loopback and not address.is_link_local:
        return address.compressed
    return ""


def validate_private_lan_address(host: str) -> str:
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError as error:
        raise ValueError("Enter this computer's private LAN IP address") from error
    if (
        address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or not address.is_private
    ):
        raise ValueError("Phone pairing is restricted to this computer's private LAN IP")
    return address.compressed


class EmbeddedApiServer:
    def __init__(self, store: FileStore, importer: ImportService, port: int = 8765) -> None:
        self.store = store
        self.importer = importer
        self.port = port
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._pairing: PairingManager | None = None
        self._identity: TlsIdentity | None = None
        self._host: str | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._server.started

    def start(self, host: str) -> None:
        address = self._validate_host(host)
        normalized_host = address.compressed
        if self.is_running:
            if normalized_host != self._host:
                raise ValueError("Desk's phone connection is already bound to another interface")
            return

        identity = create_tls_identity(self.store.root / "tls", normalized_host)
        pairing = PairingManager(self.store.database)
        app = create_app(self.store, self.importer, pairing, allow_remote=True)
        config = uvicorn.Config(
            app,
            host=normalized_host,
            port=self.port,
            ssl_certfile=str(identity.certificate_path),
            ssl_keyfile=str(identity.private_key_path),
            access_log=False,
            log_level="warning",
            proxy_headers=False,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, name="desk-lan-api", daemon=True)
        self._server = server
        self._thread = thread
        self._host = normalized_host
        self._identity = identity
        self._pairing = pairing
        thread.start()

        deadline = time.monotonic() + 3
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        if not server.started:
            self.stop()
            raise RuntimeError("Could not start Desk's private TLS server on port 8765")
        self.port = int(server.servers[0].sockets[0].getsockname()[1])

    def create_pairing_session(self, host: str) -> PairingSession:
        self.start(host)
        if self._identity is None or self._pairing is None or self._server is None:
            raise RuntimeError("Desk's secure phone service is unavailable")
        code = self._pairing.issue_code()
        remaining_seconds = self._pairing.code_ttl_seconds
        url_host = f"[{self._host}]" if ":" in (self._host or "") else self._host
        server_url = f"https://{url_host}:{self.port}"
        return PairingSession(
            server_url=server_url,
            certificate_fingerprint=self._identity.fingerprint_sha256,
            qr_payload=pairing_qr_payload(server_url, self._identity.fingerprint_sha256, code),
            expires_in_seconds=remaining_seconds,
        )

    def stop(self) -> None:
        if self._server is None:
            return
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=3)
        if self._thread is not None and self._thread.is_alive():
            self._server.force_exit = True
            self._thread.join(timeout=2)
        self._server = None
        self._thread = None
        self._pairing = None

    @staticmethod
    def _validate_host(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
        try:
            address = ipaddress.ip_address(host.strip())
        except ValueError as error:
            raise ValueError("Enter this computer's private LAN IP address") from error
        if (
            address.is_unspecified
            or address.is_multicast
            or address.is_link_local
            or (not address.is_loopback and not address.is_private)
        ):
            raise ValueError("Phone pairing is restricted to a loopback or private LAN IP")
        return address
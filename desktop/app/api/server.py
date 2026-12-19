import argparse
import ipaddress
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from desktop.app.api.app import create_app
from desktop.app.api.auth import PairingManager
from desktop.app.api.pairing_qr import save_pairing_qr
from desktop.app.api.tls_identity import create_tls_identity
from desktop.app.services.import_service import ImportService
from desktop.app.storage.file_store import FileStore


def default_data_dir() -> Path:
    return Path.home() / ".local" / "share" / "desk"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run Desk's API on loopback or an explicitly selected private LAN address"
    )
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Private IP address to bind to; non-loopback uses TLS and pairing QR",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--rotate-tls-identity",
        action="store_true",
        help="Replace the LAN TLS certificate and require paired clients to trust the new QR identity",
    )
    arguments = parser.parse_args()

    try:
        address = ipaddress.ip_address(arguments.host)
    except ValueError:
        parser.error("--host must be a loopback or private IP address")
    if address.is_unspecified or address.is_multicast or address.is_link_local:
        parser.error("--host must identify a loopback or private LAN interface")
    is_loopback = address.is_loopback
    if not is_loopback and not address.is_private:
        parser.error("LAN access is limited to private IP addresses")
    if is_loopback and arguments.rotate_tls_identity:
        parser.error("--rotate-tls-identity is only valid for a private LAN address")
    if not 1 <= arguments.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    store = FileStore(arguments.data_dir)
    importer = ImportService(store)
    pairing = PairingManager(store.database)
    code_issued_at = time.monotonic()
    code = pairing.issue_code()
    code_ttl_seconds = pairing.code_ttl_seconds
    app = create_app(store, importer, pairing, allow_remote=not is_loopback)
    server_options: dict[str, object] = {
        "host": address.compressed,
        "port": arguments.port,
        "proxy_headers": False,
    }

    if is_loopback:
        print(f"Loopback-only pairing code (expires in {code_ttl_seconds:g} seconds): {code}", flush=True)
    else:
        try:
            identity = create_tls_identity(
                arguments.data_dir / "tls",
                address.compressed,
                rotate=arguments.rotate_tls_identity,
            )
        except (OSError, ValueError) as error:
            parser.error(str(error))
        if arguments.rotate_tls_identity:
            print("TLS identity rotated; paired clients must approve the new QR fingerprint.", flush=True)
        url_host = f"[{address.compressed}]" if address.version == 6 else address.compressed
        pairing_url = f"https://{url_host}:{arguments.port}"
        with tempfile.TemporaryDirectory(prefix="desk-pairing-") as temporary_directory:
            qr_path = Path(temporary_directory) / "pairing.svg"
            save_pairing_qr(qr_path, pairing_url, identity.fingerprint_sha256, code)
            remaining_ttl = code_ttl_seconds - (time.monotonic() - code_issued_at)
            if remaining_ttl <= 0:
                parser.error("The pairing code expired before the QR was ready; restart the server")
            print(f"Desk TLS identity SHA-256: {identity.fingerprint_sha256}", flush=True)
            print(f"Scan the Desk pairing QR within {remaining_ttl:g} seconds.", flush=True)
            server_options["ssl_certfile"] = str(identity.certificate_path)
            server_options["ssl_keyfile"] = str(identity.private_key_path)
            expiration_timer = threading.Timer(
                remaining_ttl,
                qr_path.unlink,
                kwargs={"missing_ok": True},
            )
            expiration_timer.daemon = True
            expiration_timer.start()
            opened = webbrowser.open(qr_path.as_uri())
            if not opened:
                print(f"Open this temporary QR file: {qr_path}", flush=True)
            try:
                uvicorn.run(app, **server_options)
            finally:
                expiration_timer.cancel()
                qr_path.unlink(missing_ok=True)
        return

    uvicorn.run(app, **server_options)

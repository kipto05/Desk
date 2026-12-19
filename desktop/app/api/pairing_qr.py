from __future__ import annotations

import json
from pathlib import Path

import segno


def pairing_qr_payload(
        server_url: str,
        certificate_fingerprint: str,
        pairing_code: str,
) -> str:
    return json.dumps(
        {
            "version": 1,
            "server_url": server_url,
            "certificate_sha256": certificate_fingerprint,
            "pairing_code": pairing_code,
        },
        separators=(",", ":"),
    )


def save_pairing_qr(
        path: Path,
        server_url: str,
        certificate_fingerprint: str,
        pairing_code: str,
) -> None:
    segno.make_qr(pairing_qr_payload(server_url, certificate_fingerprint, pairing_code)).save(
        str(path),
        kind="svg",
        scale=8,
        border=4,
    )
from __future__ import annotations

import ipaddress
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


@dataclass(frozen=True)
class TlsIdentity:
    certificate_path: Path
    private_key_path: Path
    fingerprint_sha256: str


def _write_private_file(path: Path, content: bytes, mode: int) -> None:
    descriptor, temporary_name = tempfile.mkstemp(prefix=".desk-identity-", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as target:
            target.write(content)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _fingerprint(certificate: x509.Certificate) -> str:
    der_certificate = certificate.public_bytes(serialization.Encoding.DER)
    return sha256(der_certificate).hexdigest()


def create_tls_identity(identity_directory: Path, host: str, rotate: bool = False) -> TlsIdentity:
    try:
        address = ipaddress.ip_address(host)
    except ValueError as error:
        raise ValueError("TLS identity host must be an IP address") from error
    if (
        address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or (not address.is_loopback and not address.is_private)
    ):
        raise ValueError("TLS identity host must be a loopback or private interface address")

    if identity_directory.is_symlink():
        raise ValueError("TLS identity directory cannot be a symbolic link")
    identity_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not stat.S_ISDIR(identity_directory.lstat().st_mode):
        raise ValueError("TLS identity path must be a directory")
    os.chmod(identity_directory, 0o700)

    certificate_path = identity_directory / "server-cert.pem"
    private_key_path = identity_directory / "server-key.pem"
    for path in (certificate_path, private_key_path):
        if path.is_symlink():
            raise ValueError("TLS identity files cannot be symbolic links")

    certificate_exists = certificate_path.exists()
    private_key_exists = private_key_path.exists()
    if certificate_exists != private_key_exists and not rotate:
        raise ValueError("TLS certificate and key must both be present")

    if certificate_exists and private_key_exists and not rotate:
        private_key = serialization.load_pem_private_key(private_key_path.read_bytes(), password=None)
        certificate = x509.load_pem_x509_certificate(certificate_path.read_bytes())
        private_public = private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        certificate_public = certificate.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        subject_alternative_names = certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value
        if private_public != certificate_public:
            raise ValueError("TLS certificate does not match its private key")
        if address not in subject_alternative_names.get_values_for_type(x509.IPAddress):
            raise ValueError("Existing TLS certificate is for a different host; re-pair after rotating the identity")
        now = datetime.now(UTC)
        if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
            raise ValueError("Existing TLS identity is expired or not yet valid; rotate it and re-pair")
        os.chmod(private_key_path, 0o600)
        return TlsIdentity(certificate_path, private_key_path, _fingerprint(certificate))

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(UTC).replace(tzinfo=None)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Desk local inbox")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    private_key_bytes = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    certificate_bytes = certificate.public_bytes(serialization.Encoding.PEM)
    _write_private_file(private_key_path, private_key_bytes, 0o600)
    _write_private_file(certificate_path, certificate_bytes, 0o600)
    return TlsIdentity(certificate_path, private_key_path, _fingerprint(certificate))
import hashlib
import hmac
import secrets
import threading
import time
import unicodedata
import uuid
from collections import defaultdict, deque
from collections.abc import Callable

from desktop.app.storage.database import Database
from desktop.app.storage.models import PairedDevice


class PairingError(ValueError):
    pass


class PairingRateLimited(PairingError):
    pass


class PairingManager:
    def __init__(
        self,
        database: Database,
        code_ttl_seconds: float = 120,
        attempt_limit: int = 5,
        attempt_window_seconds: float = 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.database = database
        self.code_ttl_seconds = code_ttl_seconds
        self.attempt_limit = attempt_limit
        self.attempt_window_seconds = attempt_window_seconds
        self.clock = clock
        self._lock = threading.Lock()
        self._active_code_digest: str | None = None
        self._code_expires_at = 0.0
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def issue_code(self) -> str:
        code = secrets.token_urlsafe(16)
        with self._lock:
            self._active_code_digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
            self._code_expires_at = self.clock() + self.code_ttl_seconds
        return code

    def exchange(self, code: str, device_name: str, client_key: str) -> tuple[PairedDevice, str]:
        now = self.clock()
        with self._lock:
            attempts = self._attempts[client_key]
            while attempts and now - attempts[0] >= self.attempt_window_seconds:
                attempts.popleft()
            if len(attempts) >= self.attempt_limit:
                raise PairingRateLimited("Too many pairing attempts")
            attempts.append(now)

            supplied_digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
            valid = (
                self._active_code_digest is not None
                and now < self._code_expires_at
                and hmac.compare_digest(supplied_digest, self._active_code_digest)
            )
            if not valid:
                if now >= self._code_expires_at:
                    self._active_code_digest = None
                raise PairingError("Pairing code is invalid or expired")
            self._active_code_digest = None

        name = self._sanitize_device_name(device_name)
        token = f"desk_{secrets.token_urlsafe(32)}"
        device = PairedDevice(
            id=uuid.uuid4().hex,
            name=name,
            created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        )
        device = self.database.add_device(device)
        return device, token

    def authenticate(self, token: str) -> PairedDevice | None:
        if not token.startswith("desk_") or len(token) > 128:
            return None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        device = self.database.get_device_by_token_hash(token_hash)
        if device is None or not hmac.compare_digest(device.token_hash, token_hash):
            return None
        return device

    @staticmethod
    def _sanitize_device_name(value: str) -> str:
        name = "".join(character for character in value if unicodedata.category(character)[0] != "C")
        name = " ".join(name.split())[:64]
        return name or "Unnamed device"

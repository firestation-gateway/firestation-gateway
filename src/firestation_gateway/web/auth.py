"""Authentication of the web front-end.

There is one admin user. The password is stored as scrypt hash in the web
configuration file (web.yaml, only readable by its owner) together with
the secret used to sign the session cookies.
"""

import base64
import hashlib
import hmac
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

import yaml

# scrypt parameters (memory: 128 * N * r bytes = 16 MiB)
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
MIN_PASSWORD_LENGTH = 8


def hash_password(password: str) -> str:
    """Return a hash of the password: scrypt$N$r$p$salt$hash (base64)."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P
    )
    b64 = base64.b64encode
    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}$"
        f"{b64(salt).decode()}${b64(digest).decode()}"
    )


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against a hash of hash_password()."""
    try:
        algo, n, r, p, salt, digest = password_hash.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


class WebConfig:
    """Web configuration file: password hash and session secret."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.password_hash: Optional[str] = None
        self.session_secret: str = ""
        if path.exists():
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            self.password_hash = data.get("password_hash")
            self.session_secret = data.get("session_secret", "")
        if not self.session_secret:
            self.session_secret = secrets.token_hex(32)

    @property
    def fingerprint(self) -> str:
        """Changes with the password: invalidates all sessions."""
        return hashlib.sha256((self.password_hash or "").encode()).hexdigest()

    def set_password(self, password: str) -> None:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(
                f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} "
                "Zeichen lang sein."
            )
        self.password_hash = hash_password(password)
        self.save()

    def check_password(self, password: str) -> bool:
        if not self.password_hash:
            return False
        return verify_password(password, self.password_hash)

    def save(self) -> None:
        """Write the file atomically, only readable by the owner."""
        text = yaml.safe_dump(
            {
                "password_hash": self.password_hash,
                "session_secret": self.session_secret,
            }
        )
        fd, tmp = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}."
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            os.unlink(tmp)
            raise


class LoginLimiter:
    """Slows down guessing of the password.

    After MAX_FAILURES failed logins from an address, further logins from
    it are blocked for BLOCK_TIME seconds.
    """

    MAX_FAILURES = 5
    BLOCK_TIME = 60.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}

    def blocked(self, address: str) -> float:
        """Return the remaining block time in s (0: not blocked)."""
        with self._lock:
            count, since = self._failures.get(address, (0, 0.0))
            if count < self.MAX_FAILURES:
                return 0.0
            remaining = since + self.BLOCK_TIME - time.monotonic()
            if remaining <= 0:
                del self._failures[address]
                return 0.0
            return remaining

    def failed(self, address: str) -> None:
        with self._lock:
            count, _ = self._failures.get(address, (0, 0.0))
            self._failures[address] = (count + 1, time.monotonic())

    def succeeded(self, address: str) -> None:
        with self._lock:
            self._failures.pop(address, None)

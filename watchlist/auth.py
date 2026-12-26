"""The optional password: storing it, checking it, and remembering who is signed in."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import secrets
import threading
import time
from typing import Optional

from .config import Config
from .db import Database, now

ITERATIONS = 600_000
SESSION_DAYS = 90
MIN_LENGTH = 10
MAX_LENGTH = 1000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        ITERATIONS, base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii")
    )


def matches(password: str, stored: str) -> bool:
    try:
        name, iterations, salt, digest = stored.split("$")
        if name != "pbkdf2_sha256":
            return False
        expected = base64.b64decode(digest, validate=True)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), base64.b64decode(salt, validate=True), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


class TooManyAttempts(Exception):
    def __init__(self, seconds: int):
        super().__init__("Too many wrong passwords. Try again in {} seconds.".format(seconds))
        self.seconds = seconds


class Doorkeeper:
    """Decides who may come in. Without a password everyone who reaches the server may."""

    def __init__(self, config: Config, database: Database):
        self.config = config
        self.db = database
        self._lock = threading.Lock()
        self._failures = 0
        self._closed_until = 0.0
        # A program sends the password with every request. Remember the right one, scrambled with
        # a key that only exists while the server runs, so the slow check happens once.
        self._key = secrets.token_bytes(32)
        self._known = b""

    @property
    def is_open(self) -> bool:
        return not self.config.has_password

    def check_password(self, password: str) -> bool:
        """Slow on purpose, and slower still after wrong attempts."""
        if not password or len(password) > MAX_LENGTH:
            return False
        scrambled = hmac.new(self._key, password.encode("utf-8"), hashlib.sha256).digest()
        if self._known and hmac.compare_digest(scrambled, self._known):
            return True
        with self._lock:
            wait = self._closed_until - time.monotonic()
            if wait > 0:
                raise TooManyAttempts(int(wait) + 1)
            if self.config.password:
                right = hmac.compare_digest(
                    hashlib.sha256(password.encode("utf-8")).digest(),
                    hashlib.sha256(self.config.password.encode("utf-8")).digest(),
                )
            else:
                right = matches(password, self.config.password_hash or "")
            if right:
                self._known = scrambled
                self._failures = 0
                return True
            self._failures += 1
            if self._failures >= 5:
                self._closed_until = time.monotonic() + min(300, 5 * 2 ** (self._failures - 5))
            return False

    # Sessions. Only a hash is stored, so the database alone does not let anyone in.

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _fingerprint(self) -> str:
        """Changes with the password, so a new password signs everyone out."""
        secret = self.config.password_hash or hashlib.sha256((self.config.password or "").encode("utf-8")).hexdigest()
        return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]

    def start_session(self) -> str:
        token = secrets.token_urlsafe(32)
        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=SESSION_DAYS)
        with self.db.write() as con:
            con.execute(
                "INSERT INTO sessions (token_hash, created_at, expires_at) VALUES (?, ?, ?)",
                (self._digest(token + self._fingerprint()), now(), expires.strftime("%Y-%m-%dT%H:%M:%SZ")),
            )
        return token

    def has_session(self, token: Optional[str]) -> bool:
        if not token or len(token) > 100:
            return False
        with self.db.read() as con:
            row = con.execute(
                "SELECT 1 FROM sessions WHERE token_hash = ? AND expires_at > ?",
                (self._digest(token + self._fingerprint()), now()),
            ).fetchone()
        return row is not None

    def end_session(self, token: Optional[str]) -> None:
        if token:
            with self.db.write() as con:
                con.execute("DELETE FROM sessions WHERE token_hash = ?", (self._digest(token + self._fingerprint()),))

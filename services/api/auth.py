"""Local password and replay-protected TOTP, with short-lived in-memory sessions."""

import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from collections import deque
from contextlib import closing
from pathlib import Path
from threading import Lock, Semaphore
from time import monotonic, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

type Role = Literal["owner", "operator", "researcher", "viewer"]


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: str = Field(pattern=r"^[a-z0-9._-]{1,48}$")
    role: Role
    salt: str = Field(pattern=r"^[a-f0-9]{32}$")
    verifier: SecretStr
    totp: SecretStr
    recovery_hashes: tuple[str, ...] = Field(default=(), max_length=12)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identities: tuple[Identity, ...] = Field(min_length=1, max_length=32)
    fixture_key: SecretStr | None = None
    profile: Literal["production_generated"] | None = None


def password_verifier(value: str, salt: bytes) -> str:
    return hashlib.scrypt(
        value.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2, dklen=32
    ).hex()


def recovery_hash(code: str, salt: bytes) -> str:
    return hashlib.sha256(b"SaneTrade recovery v1\0" + salt + code.encode("ascii")).hexdigest()


def totp_value(seed: bytes, counter: int, digits: int = 6) -> str:
    digest = hmac.new(seed, counter.to_bytes(8, "big"), "sha1").digest()
    offset = digest[-1] & 15
    value = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(value % (10**digits)).zfill(digits)


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    login: str = Field(max_length=48)
    password: SecretStr = Field(min_length=1, max_length=128)
    code: SecretStr = Field(min_length=6, max_length=32)


class LoginResult(BaseModel):
    access_token: str
    expires_in: int
    role: str


class Auth:
    def __init__(self, path: Path, counters: Path, *, production: bool = False):
        if os.name == "posix" and path.stat().st_mode & 0o007:
            raise ValueError("Authentication configuration must be private")
        with path.open("rb") as stream:
            raw = stream.read(48 * 1024 + 1)
        if len(raw) > 48 * 1024:
            raise ValueError("Authentication configuration exceeds its limit")
        configured = Credentials.model_validate_json(raw)
        if production and (
            configured.profile != "production_generated"
            or any(len(identity.recovery_hashes) != 8 for identity in configured.identities)
        ):
            raise ValueError(
                "Production requires independent generated credentials and recovery codes"
            )
        key = configured.fixture_key.get_secret_value() if configured.fixture_key else ""
        if key and not re.fullmatch(r"[a-f0-9]{64}", key):
            raise ValueError("Invalid fixture signing key")
        self.fixture_key: bytes | None = bytes.fromhex(key) if key else None
        self.store = counters
        self.identities: dict[str, tuple[Role, bytes, str, bytes, tuple[str, ...]]] = {}
        self.sessions: dict[str, tuple[float, Role, str]] = {}
        self.attempts: deque[float] = deque()
        self.lock = Lock()
        self.work = Semaphore(1)
        for item in configured.identities:
            verifier = item.verifier.get_secret_value()
            seed = base64.b32decode(item.totp.get_secret_value(), casefold=True)
            if (
                item.login in self.identities
                or not re.fullmatch(r"[a-f0-9]{64}", verifier)
                or len(seed) < 20
                or len(set(item.recovery_hashes)) != len(item.recovery_hashes)
                or any(not re.fullmatch(r"[a-f0-9]{64}", digest) for digest in item.recovery_hashes)
            ):
                raise ValueError("Invalid local authentication identity")
            self.identities[item.login] = (
                item.role,
                bytes.fromhex(item.salt),
                verifier,
                seed,
                item.recovery_hashes,
            )
        if sum(item[0] == "owner" for item in self.identities.values()) != 1:
            raise ValueError("Exactly one owner identity must be provisioned")
        try:
            descriptor = os.open(self.store, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if os.name == "posix" and self.store.stat().st_mode & 0o077:
                raise ValueError("Replay counter file must be private") from None
        else:
            os.close(descriptor)
        with closing(sqlite3.connect(self.store, timeout=3)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS totp_counter (
                    login TEXT NOT NULL, seed_digest TEXT NOT NULL, counter INTEGER NOT NULL,
                    PRIMARY KEY (login, seed_digest)
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS used_recovery (
                    login TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(login, digest)
                )
            """)

    def _consume_recovery(self, login: str, digest: str) -> bool:
        with closing(sqlite3.connect(self.store, timeout=3)) as db, db:
            return (
                db.execute(
                    "INSERT INTO used_recovery VALUES (?, ?) ON CONFLICT DO NOTHING",
                    (login, digest),
                ).rowcount
                == 1
            )

    def _consume_counter(self, login: str, seed: bytes, counter: int) -> bool:
        with closing(sqlite3.connect(self.store, timeout=3)) as db, db:
            result = db.execute(
                """INSERT INTO totp_counter VALUES(?,?,?)
                   ON CONFLICT(login, seed_digest) DO UPDATE SET counter=excluded.counter
                   WHERE excluded.counter > totp_counter.counter""",
                (login, hashlib.sha256(seed).hexdigest(), counter),
            )
            return result.rowcount == 1

    def login(self, body: LoginBody, *, at: float | None = None) -> LoginResult | None:
        now = monotonic()
        with self.lock:
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 5:
                return None
            self.attempts.append(now)
        if not self.work.acquire(blocking=False):
            return None
        try:
            found = self.identities.get(body.login)
            role, salt, desired, seed, recovery = (
                found if found else ("viewer", bytes(16), "0" * 64, bytes(20), ())
            )
            submitted = password_verifier(body.password.get_secret_value(), salt)
            if not hmac.compare_digest(submitted, desired) or found is None:
                return None
            code = body.code.get_secret_value()
            if re.fullmatch(r"[a-f0-9]{32}", code):
                digest = recovery_hash(code, salt)
                if not any(hmac.compare_digest(item, digest) for item in recovery):
                    return None
                if not self._consume_recovery(body.login, digest):
                    return None
            elif not self._check_totp(body.login, seed, code, at):
                return None
        finally:
            self.work.release()
        return self._issue_verified(body.login, role)

    def _issue_verified(self, login: str, role: Role) -> LoginResult | None:
        """Only after both factors were consumed for this configured identity."""
        if login not in self.identities or self.identities[login][0] != role:
            return None
        now = monotonic()
        token = secrets.token_urlsafe(32)
        ttl = 900
        with self.lock:
            self.sessions = {key: data for key, data in self.sessions.items() if data[0] > now}
            if len(self.sessions) >= 128:
                return None
            self.sessions[token] = (now + ttl, role, login)
        return LoginResult(access_token=token, expires_in=ttl, role=role)

    def _check_totp(self, login: str, seed: bytes, code: str, at: float | None) -> bool:
        if not re.fullmatch(r"[0-9]{6}", code):
            return False
        counter = int(time() if at is None else at) // 30
        matching = next(
            (
                step
                for step in (counter, counter - 1, counter + 1)
                if step >= 0 and hmac.compare_digest(totp_value(seed, step), code)
            ),
            None,
        )
        return matching is not None and self._consume_counter(login, seed, matching)

    def role(self, bearer: str) -> Role | None:
        session = self.session(bearer)
        return session[1] if session else None

    def session(self, bearer: str) -> tuple[float, Role, str] | None:
        with self.lock:
            session = self.sessions.get(bearer)
            if session is not None and session[0] > monotonic():
                return session
            self.sessions.pop(bearer, None)
            return None

    def revoke(self, bearer: str) -> None:
        with self.lock:
            self.sessions.pop(bearer, None)

"""Durable managed-user credentials, MFA enrollment, revocation and security audit."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore
from time import time
from typing import Literal, cast
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel

from services.api import mobile_bindings
from services.api.auth import password_verifier, recovery_hash, totp_value
from services.api.research_approval import ResearchApprovals

type Permission = Literal[
    "dashboard",
    "research",
    "strategies",
    "backtest",
    "optimization",
    "scanner",
    "ai",
    "data",
    "strategy_write",
    "backtest_execute",
    "optimization_execute",
    "historical_research_execute",
    "ai_execute",
]
READ_PERMISSIONS: frozenset[Permission] = frozenset(
    {"dashboard", "research", "strategies", "backtest", "optimization", "scanner", "ai", "data"}
)
BUILT_INS: dict[str, frozenset[Permission]] = {
    "viewer": frozenset({"dashboard"}),
    "analyst": frozenset({"dashboard", "research", "strategies", "backtest", "optimization"}),
    "backtest-researcher": frozenset(
        {
            "dashboard",
            "research",
            "strategies",
            "backtest",
            "optimization",
            "strategy_write",
            "backtest_execute",
            "optimization_execute",
            "historical_research_execute",
        }
    ),
    "admin": READ_PERMISSIONS,
}
SESSION_SECONDS = 900
SESSION_MAX_SECONDS = 8 * 60 * 60
ACTIVATION_SECONDS = 86400
ENROLLMENT_SECONDS = 600


class Account(BaseModel):
    login: str
    name: str
    description: str
    role: str
    enabled: bool
    enrolled: bool
    deleted: bool
    recipient_id: str | None
    mobile_pending_suffix: str | None = None
    mobile_verified: bool = False


class MemberSession(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime


class SecurityEvent(BaseModel):
    actor: str
    event: str
    at: datetime


class AccountError(Exception):
    pass


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def private_state_key(path: Path) -> bytes:
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
            temporary = Path(pending.name)
            try:
                pending.write(secrets.token_bytes(32))
                pending.flush()
                os.fsync(pending.fileno())
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
            finally:
                # Close first so this also works on Windows.
                pending.close()
                temporary.unlink()
    if path.is_symlink() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError("Managed authentication key must be private")
    return path.read_bytes()


class Accounts:
    def __init__(self, path: Path, reserved: frozenset[str]):
        self.path = path
        self.reserved = reserved
        self.work = BoundedSemaphore(1)
        key_path = path.with_suffix(".managed.key")
        if not key_path.exists():
            with self.db() as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='member'").fetchone():
                    raise ValueError("Managed authentication key unavailable")
        key = private_state_key(key_path)
        self.cipher = AESGCM(key)
        self.research_approvals = ResearchApprovals(path, key)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS member_role(
                    name TEXT PRIMARY KEY, permissions TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS member(
                    login TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
                    role TEXT NOT NULL, salt BLOB NOT NULL, verifier TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1, deleted INTEGER NOT NULL DEFAULT 0,
                    recipient_id TEXT UNIQUE, activation TEXT, activation_until INTEGER,
                    seed BLOB, last_counter INTEGER, recovery TEXT NOT NULL DEFAULT '[]');
                CREATE TABLE IF NOT EXISTS member_mobile_pending(
                    login TEXT PRIMARY KEY REFERENCES member(login), sealed BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS member_enrollment(
                    login TEXT PRIMARY KEY REFERENCES member(login), token TEXT NOT NULL UNIQUE,
                    salt BLOB NOT NULL, verifier TEXT NOT NULL, seed BLOB NOT NULL,
                    until INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS member_session(
                    id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, login TEXT NOT NULL
                        REFERENCES member(login), created INTEGER NOT NULL,
                    expires INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS member_session_login ON member_session(login, expires);
                CREATE TABLE IF NOT EXISTS member_audit(
                    id INTEGER PRIMARY KEY, login TEXT NOT NULL, actor TEXT NOT NULL,
                    event TEXT NOT NULL, at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS member_audit_login ON member_audit(login, id DESC);
                CREATE TABLE IF NOT EXISTS member_attempt(
                    login TEXT PRIMARY KEY, bucket INTEGER NOT NULL, attempts INTEGER NOT NULL);
            """)

    @contextmanager
    def db(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def record(db: sqlite3.Connection, login: str, actor: str, event: str) -> None:
        db.execute(
            "INSERT INTO member_audit(login,actor,event,at) VALUES (?,?,?,?)",
            (login, actor, event, int(time())),
        )

    @staticmethod
    def row(db: sqlite3.Connection, login: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM member WHERE login=? AND NOT deleted", (login,)).fetchone()
        if row is None:
            raise AccountError("account_missing")
        return cast(sqlite3.Row, row)

    def public(self, db: sqlite3.Connection, row: sqlite3.Row) -> Account:
        login = row["login"]
        pending = mobile_bindings.pending(self, db, login)
        verified = bool(
            not row["deleted"]
            and db.execute("SELECT 1 FROM sqlite_master WHERE name='member_mobile'").fetchone()
            and db.execute("SELECT 1 FROM member_mobile WHERE login=?", (login,)).fetchone()
        )
        return Account(
            login=row["login"],
            name=row["name"],
            description=row["description"],
            role=row["role"],
            enabled=bool(row["enabled"]),
            enrolled=row["seed"] is not None,
            deleted=bool(row["deleted"]),
            recipient_id=row["recipient_id"],
            mobile_pending_suffix=pending[-4:] if pending else None,
            mobile_verified=verified,
        )

    def list_accounts(self) -> list[Account]:
        with self.db() as db:
            return [
                self.public(db, row) for row in db.execute("SELECT * FROM member ORDER BY login")
            ]

    def roles(self) -> dict[str, frozenset[Permission]]:
        with self.db() as db:
            return {
                **BUILT_INS,
                **{
                    row["name"]: frozenset(json.loads(row["permissions"]))
                    for row in db.execute("SELECT * FROM member_role ORDER BY name")
                },
            }

    def save_role(self, name: str, permissions: set[Permission], actor: str) -> None:
        if name in BUILT_INS or name in {"owner", "operator", "researcher"}:
            raise AccountError("reserved_role")
        with self.db(write=True) as db:
            db.execute(
                """INSERT INTO member_role VALUES(?,?) ON CONFLICT(name)
                   DO UPDATE SET permissions=excluded.permissions""",
                (name, json.dumps(sorted(permissions))),
            )
            db.execute(
                "DELETE FROM member_session WHERE login IN (SELECT login FROM member WHERE role=?)",
                (name,),
            )
            self.record(db, actor, actor, "role_updated")

    @staticmethod
    def check_role(db: sqlite3.Connection, role: str) -> None:
        if (
            role not in BUILT_INS
            and not db.execute("SELECT 1 FROM member_role WHERE name=?", (role,)).fetchone()
        ):
            raise AccountError("role_missing")

    def create(
        self,
        login: str,
        name: str,
        description: str,
        role: str,
        password: str,
        actor: str,
        mobile: str | None = None,
    ) -> str:
        if login in self.reserved:
            raise AccountError("login_reserved")
        activation = secrets.token_urlsafe(24)
        salt, verifier = self.hash_new(password)
        try:
            with self.db(write=True) as db:
                self.check_role(db, role)
                db.execute(
                    """INSERT INTO member(login,name,description,role,salt,verifier,
                              activation,activation_until) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        login,
                        name,
                        description,
                        role,
                        salt,
                        verifier,
                        digest(activation),
                        int(time()) + ACTIVATION_SECONDS,
                    ),
                )
                mobile_bindings.reserve(self, db, login, mobile)
                self.record(db, login, actor, "created")
        except sqlite3.IntegrityError:
            raise AccountError("login_exists") from None
        return activation

    def change(
        self,
        login: str,
        actor: str,
        *,
        name: str,
        description: str,
        role: str,
        enabled: bool,
        recipient_id: str | None,
        mobile: str | None = None,
        cancel_pending: bool = False,
    ) -> Account:
        try:
            with self.db(write=True) as db:
                previous = self.row(db, login)
                self.check_role(db, role)
                db.execute(
                    "UPDATE member SET name=?,description=?,role=?,enabled=?,recipient_id=? "
                    "WHERE login=?",
                    (name, description, role, enabled, recipient_id, login),
                )
                if not enabled or role != previous["role"]:
                    self.revoke_all(db, login)
                self.record(db, login, actor, "updated")
                if cancel_pending:
                    db.execute("DELETE FROM member_mobile_pending WHERE login=?", (login,))
                    if db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='member_mobile_delivery'"
                    ).fetchone():
                        db.execute("DELETE FROM member_mobile_delivery WHERE login=?", (login,))
                mobile_bindings.reserve(self, db, login, mobile)
                if mobile or cancel_pending:
                    self.record(db, login, actor, "mobile_reservation_updated")
                return self.public(db, self.row(db, login))
        except sqlite3.IntegrityError:
            raise AccountError("recipient_in_use") from None

    @staticmethod
    def revoke_all(db: sqlite3.Connection, login: str) -> None:
        db.execute("DELETE FROM member_session WHERE login=?", (login,))

    def delete(self, login: str, actor: str) -> None:
        with self.db(write=True) as db:
            self.row(db, login)
            db.execute(
                """UPDATE member SET deleted=1, enabled=0, recipient_id=NULL,
                   activation=NULL,activation_until=NULL,salt=X'',verifier='',seed=NULL,
                   last_counter=NULL,recovery='[]' WHERE login=?""",
                (login,),
            )
            db.execute("DELETE FROM member_enrollment WHERE login=?", (login,))
            self.revoke_all(db, login)
            db.execute("DELETE FROM member_mobile_pending WHERE login=?", (login,))
            self.record(db, login, actor, "deleted")

    def reset(self, login: str, actor: str, password: str) -> str:
        activation = secrets.token_urlsafe(24)
        salt, verifier = self.hash_new(password)
        with self.db(write=True) as db:
            self.row(db, login)
            db.execute(
                """UPDATE member SET salt=?,verifier=?,activation=?,activation_until=?,
                   seed=NULL,last_counter=NULL,recovery='[]' WHERE login=?""",
                (salt, verifier, digest(activation), int(time()) + ACTIVATION_SECONDS, login),
            )
            db.execute("DELETE FROM member_enrollment WHERE login=?", (login,))
            self.revoke_all(db, login)
            self.record(db, login, actor, "credentials_reset")
        return activation

    def _seal(self, login: str, seed: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        return nonce + self.cipher.encrypt(nonce, seed, login.encode())

    def _unseal(self, login: str, seed: bytes) -> bytes:
        return self.cipher.decrypt(seed[:12], seed[12:], login.encode())

    def hash_new(self, password: str) -> tuple[bytes, str]:
        if not self.work.acquire(blocking=False):
            raise AccountError("authentication_busy")
        try:
            salt = secrets.token_bytes(16)
            return salt, password_verifier(password, salt)
        finally:
            self.work.release()

    def password_ok(self, password: str, row: sqlite3.Row | None) -> bool:
        if not self.work.acquire(blocking=False):
            raise AccountError("authentication_busy")
        try:
            salt, reference = (row["salt"], row["verifier"]) if row else (bytes(16), "0" * 64)
            return (
                hmac.compare_digest(password_verifier(password, salt), reference)
                and row is not None
            )
        finally:
            self.work.release()

    def attempt(self, login: str) -> bool:
        with self.db(write=True) as db:
            bucket = int(time()) // 60
            db.execute("DELETE FROM member_attempt WHERE bucket<?", (bucket - 1,))
            # A global cap also bounds attempts on fictitious accounts and scrypt work.
            for key, maximum in (("@global", 24), (login, 5)):
                count = db.execute(
                    """INSERT INTO member_attempt VALUES(?,?,1) ON CONFLICT(login) DO UPDATE SET
                       attempts=CASE WHEN bucket=excluded.bucket THEN attempts+1 ELSE 1 END,
                       bucket=excluded.bucket RETURNING attempts""",
                    (key, bucket),
                ).fetchone()[0]
                if count > maximum:
                    return False
            return True

    def begin(self, login: str, password: str, new: str, activation: str) -> tuple[str, str]:
        if not self.attempt(login):
            raise AccountError("invalid_credentials")
        with self.db() as db:
            member = db.execute(
                "SELECT * FROM member WHERE login=? AND enabled AND NOT deleted",
                (login,),
            ).fetchone()
        if (
            not self.password_ok(password, member)
            or member is None
            or member["activation"] is None
            or member["activation_until"] <= int(time())
            or not hmac.compare_digest(member["activation"], digest(activation))
            or password == new
        ):
            raise AccountError("invalid_credentials")
        salt, verifier = self.hash_new(new)
        seed = secrets.token_bytes(20)
        token = secrets.token_urlsafe(32)
        with self.db(write=True) as db:
            current = self.row(db, login)
            if not current["enabled"] or current["activation"] != member["activation"]:
                raise AccountError("invalid_credentials")
            db.execute(
                """INSERT INTO member_enrollment VALUES(?,?,?,?,?,?)
                   ON CONFLICT(login) DO UPDATE SET token=excluded.token,salt=excluded.salt,
                   verifier=excluded.verifier,seed=excluded.seed,until=excluded.until""",
                (
                    login,
                    digest(token),
                    salt,
                    verifier,
                    self._seal(login, seed),
                    min(int(time()) + ENROLLMENT_SECONDS, current["activation_until"]),
                ),
            )
        issuer = "SaneTrade Production"
        uri = (
            f"otpauth://totp/{quote(issuer + ':' + login)}?"
            f"secret={base64.b32encode(seed).decode()}&issuer={quote(issuer)}&digits=6&period=30"
        )
        return token, uri

    @staticmethod
    def counter(seed: bytes, code: str, now: int) -> int | None:
        step = now // 30
        return next(
            (
                i
                for i in (step, step - 1, step + 1)
                if hmac.compare_digest(totp_value(seed, i), code)
            ),
            None,
        )

    def finish(self, login: str, token: str, code: str) -> list[str]:
        if not self.attempt(login):
            raise AccountError("invalid_credentials")
        with self.db(write=True) as db:
            pending = db.execute(
                """SELECT e.* FROM member_enrollment e JOIN member m USING(login)
                   WHERE e.login=? AND e.token=? AND e.until>? AND m.enabled
                         AND NOT m.deleted AND m.activation IS NOT NULL""",
                (login, digest(token), int(time())),
            ).fetchone()
            if pending is None:
                raise AccountError("invalid_credentials")
            counter = self.counter(self._unseal(login, pending["seed"]), code, int(time()))
            if counter is None:
                raise AccountError("invalid_credentials")
            codes = [secrets.token_hex(16) for _ in range(8)]
            db.execute(
                """UPDATE member SET salt=?,verifier=?,seed=?,last_counter=?,recovery=?,
                   activation=NULL,activation_until=NULL WHERE login=?""",
                (
                    pending["salt"],
                    pending["verifier"],
                    pending["seed"],
                    counter,
                    json.dumps([recovery_hash(value, pending["salt"]) for value in codes]),
                    login,
                ),
            )
            db.execute("DELETE FROM member_enrollment WHERE login=?", (login,))
            self.record(db, login, login, "enrolled")
            return codes

    def login(self, login: str, password: str, code: str) -> tuple[str, str] | None:
        if not self.attempt(login):
            return None
        with self.db() as db:
            member = db.execute(
                "SELECT * FROM member WHERE login=? AND enabled AND NOT deleted "
                "AND seed IS NOT NULL",
                (login,),
            ).fetchone()
        good = self.password_ok(password, member)
        with self.db(write=True) as db:
            if member is None:
                return None
            current = self.row(db, login)
            if (
                not good
                or not current["enabled"]
                or any(current[key] != member[key] for key in ("seed", "verifier"))
            ):
                self.record(db, login, login, "login_failed")
                return None
            if re.fullmatch(r"[0-9]{6}", code):
                counter = self.counter(self._unseal(login, current["seed"]), code, int(time()))
                if counter is None or counter <= current["last_counter"]:
                    self.record(db, login, login, "login_failed")
                    return None
                db.execute("UPDATE member SET last_counter=? WHERE login=?", (counter, login))
                event = "login"
            elif re.fullmatch(r"[0-9a-f]{32}", code):
                hashed = recovery_hash(code, current["salt"])
                codes = json.loads(current["recovery"])
                if not any(hmac.compare_digest(value, hashed) for value in codes):
                    self.record(db, login, login, "login_failed")
                    return None
                codes.remove(hashed)
                db.execute("UPDATE member SET recovery=? WHERE login=?", (json.dumps(codes), login))
                event = "recovery_login"
            else:
                return None
            return self.issue_session(db, login, str(current["role"]), event)

    def issue_session(
        self, db: sqlite3.Connection, login: str, role: str, event: str
    ) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        now = int(time())
        db.execute("DELETE FROM member_session WHERE expires<=?", (now,))
        db.execute(
            "INSERT INTO member_session VALUES(?,?,?,?,?)",
            (secrets.token_hex(16), digest(token), login, now, now + SESSION_SECONDS),
        )
        self.record(db, login, login, event)
        return token, role

    def update_password(self, login: str, old: str, new: str, code: str) -> None:
        if old == new or not self.attempt(login):
            raise AccountError("invalid_credentials")
        with self.db() as db:
            current = self.row(db, login)
        if not current["enabled"] or not self.password_ok(old, current):
            raise AccountError("invalid_credentials")
        if not self.work.acquire(blocking=False):
            raise AccountError("authentication_busy")
        try:
            # Existing recovery hashes are bound to this randomly assigned account salt.
            verifier = password_verifier(new, current["salt"])
        finally:
            self.work.release()
        with self.db(write=True) as db:
            latest = self.row(db, login)
            if (
                not latest["enabled"]
                or latest["seed"] is None
                or latest["seed"] != current["seed"]
                or latest["verifier"] != current["verifier"]
            ):
                raise AccountError("invalid_credentials")
            counter = self.counter(self._unseal(login, latest["seed"]), code, int(time()))
            if counter is None or counter <= latest["last_counter"]:
                raise AccountError("invalid_credentials")
            db.execute(
                "UPDATE member SET verifier=?,last_counter=? WHERE login=?",
                (verifier, counter, login),
            )
            self.revoke_all(db, login)
            self.record(db, login, login, "password_changed")

    def principal(self, token: str) -> tuple[str, str, frozenset[Permission]] | None:
        with self.db() as db:
            row = db.execute(
                """SELECT m.login,m.role,r.permissions FROM member_session s
                   JOIN member m USING(login) LEFT JOIN member_role r ON r.name=m.role
                   WHERE token=? AND expires>? AND m.enabled AND NOT m.deleted""",
                (digest(token), int(time())),
            ).fetchone()
            if row is None:
                return None
            permissions = BUILT_INS.get(row["role"])
            if permissions is None:
                permissions = frozenset(json.loads(row["permissions"] or "[]"))
            return row["login"], row["role"], permissions

    def renew_session(self, token: str) -> int | None:
        now = int(time())
        with self.db(write=True) as db:
            row = db.execute(
                """UPDATE member_session SET expires=min(?, created+?)
                   WHERE token=? AND expires>? AND created+?>?
                         AND login IN (SELECT login FROM member WHERE enabled AND NOT deleted)
                   RETURNING expires""",
                (
                    now + SESSION_SECONDS,
                    SESSION_MAX_SECONDS,
                    digest(token),
                    now,
                    SESSION_MAX_SECONDS,
                    now,
                ),
            ).fetchone()
            return int(row["expires"]) - now if row else None

    def logout(self, token: str) -> None:
        with self.db(write=True) as db:
            result = db.execute(
                "DELETE FROM member_session WHERE token=? RETURNING login",
                (digest(token),),
            ).fetchone()
            if result:
                self.record(db, result["login"], result["login"], "logout")

    def sessions(self, login: str) -> list[MemberSession]:
        with self.db() as db:
            return [
                MemberSession(
                    id=row["id"],
                    created_at=datetime.fromtimestamp(row["created"], UTC),
                    expires_at=datetime.fromtimestamp(row["expires"], UTC),
                )
                for row in db.execute(
                    "SELECT id,created,expires FROM member_session WHERE login=? AND expires>? "
                    "ORDER BY created DESC",
                    (login, int(time())),
                )
            ]

    def revoke(self, login: str, key: str, actor: str) -> bool:
        with self.db(write=True) as db:
            if not db.execute(
                "DELETE FROM member_session WHERE login=? AND id=?", (login, key)
            ).rowcount:
                return False
            self.record(db, login, actor, "session_revoked")
            return True

    def events(self, login: str) -> list[SecurityEvent]:
        with self.db() as db:
            return [
                SecurityEvent(
                    actor=row["actor"],
                    event=row["event"],
                    at=datetime.fromtimestamp(row["at"], UTC),
                )
                for row in db.execute(
                    "SELECT actor,event,at FROM member_audit WHERE login=? "
                    "ORDER BY id DESC LIMIT 100",
                    (login,),
                )
            ]

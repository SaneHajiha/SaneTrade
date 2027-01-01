"""Encrypted owner settings and bounded, durable manual SMS attempt history."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_bytes
from typing import Annotated, Literal
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from services.api.accounts import OwnerProof
from services.api.managed_auth import private_state_key

AAD = b"sanetrade.sms.owner.settings.v1"
TEST_LIMIT = 5
type BodyId = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]
type Sender = Annotated[str, Field(pattern=r"^[0-9]{4,24}$")]
type ProviderUser = Annotated[str, Field(pattern=r"^[!-~]{1,128}$")]
type ApiKey = Annotated[SecretStr, Field(min_length=8, max_length=512)]
type Purpose = Literal["sign_in", "verify_mobile", "recover_password"]
APPROVED_BODY_IDS: dict[Purpose, int] = {
    "sign_in": 635761,
    "verify_mobile": 635762,
    "recover_password": 635763,
}

type Delivery = Literal["sending", "accepted", "delivered", "failed", "unknown"]


class SmsConflict(ValueError):
    pass


class SmsQuota(ValueError):
    pass


class Templates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test: BodyId | None = None
    sign_in: BodyId | None = None
    verify_mobile: BodyId | None = None
    recover_password: BodyId | None = None
    security_alert: BodyId | None = None
    notification: BodyId | None = None


def approved_template(templates: Templates, purpose: Purpose) -> int | None:
    configured: int | None = getattr(templates, purpose)
    return configured if configured == APPROVED_BODY_IDS[purpose] else None


class RequestedUses(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sign_in: bool = False
    recover_password: bool = False
    notifications: bool = False


class SmsSave(OwnerProof):
    revision: int = Field(strict=True, ge=0)
    username: ProviderUser
    api_key: ApiKey | None = None
    sender: Sender | None = None
    templates: Templates
    requested: RequestedUses
    test_enabled: bool


class SmsTest(OwnerProof):
    request_id: UUID
    mobile: str = Field(min_length=10, max_length=24)
    mode: Literal["sender", "template"]
    destination_confirmed: Literal[True]


class StoredSettings(BaseModel):
    username: ProviderUser
    api_key: ApiKey
    sender: Sender | None = None
    templates: Templates = Field(default_factory=Templates)
    requested: RequestedUses = Field(default_factory=RequestedUses)
    test_enabled: bool = False


class ConsoleSettings(BaseModel):
    available: bool
    revision: int = 0
    username: str | None = None
    key_stored: bool = False
    sender: str | None = None
    templates: Templates = Field(default_factory=Templates)
    requested: RequestedUses = Field(default_factory=RequestedUses)
    test_enabled: bool = False
    test_daily_limit: int = TEST_LIMIT
    external_writes: bool = False
    approved_templates: dict[Purpose, int] = Field(default_factory=lambda: APPROVED_BODY_IDS.copy())
    enabled_uses: dict[Purpose, bool] = Field(default_factory=dict)


class SmsAttempt(BaseModel):
    id: UUID
    at: datetime
    masked_mobile: str
    mode: Literal["sender", "template"]
    state: Delivery
    provider_code: int | None
    checked_at: datetime | None
    can_check_delivery: bool
    purpose: Purpose | None = None


class SmsStore:
    def __init__(self, path: Path):
        self.path = path
        self.key = path.with_suffix(".key")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self.path.is_symlink() or self.key.is_symlink():
            raise OSError("Invalid private SMS storage path")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not self.path.is_file():
                raise OSError("Invalid private SMS storage path") from None
        else:
            os.close(fd)
        if os.name == "posix" and self.path.stat().st_mode & 0o077:
            raise OSError("SMS database permissions are not private")
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sms_console_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
                    payload BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sms_manual_attempt (
                    id TEXT PRIMARY KEY, created INTEGER NOT NULL, mobile_tail TEXT NOT NULL,
                    mode TEXT NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL,
                    provider_id INTEGER, provider_code INTEGER, checked INTEGER
                );
                CREATE TABLE IF NOT EXISTS sms_auth_ref (
                    id TEXT PRIMARY KEY REFERENCES sms_manual_attempt(id), purpose TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS sms_manual_created ON sms_manual_attempt(created);
            """)
            yield db

    def _read(self, db: sqlite3.Connection) -> tuple[int, StoredSettings | None]:
        row = db.execute("SELECT revision, payload FROM sms_console_settings WHERE id=1").fetchone()
        if row is None:
            return 0, None
        if not self.key.is_file():
            raise OSError("SMS encryption key is unavailable")
        blob = row["payload"]
        settings = StoredSettings.model_validate_json(
            AESGCM(private_state_key(self.key)).decrypt(blob[:12], blob[12:], AAD)
        )
        return int(row["revision"]), settings

    def settings(self) -> tuple[int, StoredSettings | None]:
        with self.connect() as db:
            return self._read(db)

    def save(self, body: SmsSave, fallback: StoredSettings | None) -> tuple[int, StoredSettings]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            revision, current = self._read(db)
            current = current or fallback
            if body.revision != revision:
                raise SmsConflict("sms_settings_changed")
            key = body.api_key
            if key is None and current is not None and current.username == body.username:
                key = current.api_key
            if key is None:
                raise SmsConflict("sms_api_key_required")
            if any(not 33 <= ord(c) <= 126 for c in key.get_secret_value()):
                raise SmsConflict("sms_api_key_invalid")
            if (
                body.test_enabled
                or body.requested.notifications
                or body.templates.test is not None
                or body.templates.security_alert is not None
                or body.templates.notification is not None
                or any(
                    getattr(body.templates, purpose) not in (None, approved)
                    for purpose, approved in APPROVED_BODY_IDS.items()
                )
            ):
                raise SmsConflict("sms_unapproved_template_or_use")
            if (
                body.requested.sign_in
                and not (body.templates.sign_in and body.templates.verify_mobile)
                or body.requested.recover_password
                and not body.templates.recover_password
            ):
                raise SmsConflict("sms_template_or_sender_required")
            stored = StoredSettings(
                username=body.username,
                api_key=key,
                sender=body.sender,
                templates=body.templates,
                requested=body.requested,
                test_enabled=body.test_enabled,
            )
            # SecretStr stays redacted in memory representations and all response objects.
            record = stored.model_dump(mode="json")
            record["api_key"] = key.get_secret_value()
            nonce = token_bytes(12)
            payload = nonce + AESGCM(private_state_key(self.key)).encrypt(
                nonce, json.dumps(record).encode(), AAD
            )
            db.execute(
                "INSERT INTO sms_console_settings VALUES(1,?,?) "
                "ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload",
                (revision + 1, payload),
            )
            return revision + 1, stored

    def reserve_auth(
        self, key: UUID, mobile: str, purpose: Purpose, now: int, expected: StoredSettings
    ) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            revision, state = self._read(db)
            if state is not None and state != expected:
                raise SmsConflict("sms_settings_changed")
            db.execute(
                "INSERT INTO sms_manual_attempt "
                "VALUES(?,?,?,'template',?,'sending',NULL,NULL,NULL)",
                (str(key), now, mobile[-4:], revision),
            )
            db.execute("INSERT INTO sms_auth_ref(id,purpose) VALUES(?,?)", (str(key), purpose))

    def reserve(
        self,
        key: UUID,
        mobile: str,
        mode: Literal["sender", "template"],
        now: int,
    ) -> tuple[SmsAttempt, StoredSettings | None]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire(db, now)
            current = self._row(db, key)
            if current:
                return self._receipt(current), None
            revision, settings = self._read(db)
            if settings is None or not settings.test_enabled:
                raise SmsConflict("sms_test_disabled")
            if (
                mode == "sender"
                and settings.sender is None
                or mode == "template"
                and settings.templates.test is None
            ):
                raise SmsConflict("sms_template_or_sender_required")
            count, latest = db.execute(
                "SELECT count(*), max(created) FROM sms_manual_attempt WHERE created>?"
                " AND id NOT IN (SELECT id FROM sms_auth_ref)",
                (now - 86400,),
            ).fetchone()
            if count >= TEST_LIMIT or latest is not None and latest > now - 60:
                raise SmsQuota("sms_test_limit")
            db.execute(
                "INSERT INTO sms_manual_attempt VALUES(?,?,?,?,?,'sending',NULL,NULL,NULL)",
                (str(key), now, mobile[-4:], mode, revision),
            )
            return self._attempt(db, key), settings

    @staticmethod
    def _expire(db: sqlite3.Connection, now: int) -> None:
        db.execute(
            "UPDATE sms_manual_attempt SET state='unknown' WHERE state='sending' AND created<?",
            (now - 30,),
        )

    @staticmethod
    def _row(db: sqlite3.Connection, key: UUID) -> sqlite3.Row | None:
        row: sqlite3.Row | None = db.execute(
            "SELECT * FROM sms_manual_attempt LEFT JOIN sms_auth_ref USING(id) WHERE id=?",
            (str(key),),
        ).fetchone()
        return row

    def _attempt(self, db: sqlite3.Connection, key: UUID) -> SmsAttempt:
        row = self._row(db, key)
        if row is None:
            raise OSError("SMS attempt reservation is unavailable")
        return self._receipt(row)

    @staticmethod
    def _receipt(row: sqlite3.Row) -> SmsAttempt:
        return SmsAttempt(
            id=row["id"],
            at=datetime.fromtimestamp(row["created"], UTC),
            masked_mobile="••••" + row["mobile_tail"],
            mode=row["mode"],
            purpose=row["purpose"],
            state=row["state"],
            provider_code=row["provider_code"],
            can_check_delivery=row["provider_id"] is not None,
            checked_at=datetime.fromtimestamp(row["checked"], UTC)
            if row["checked"] is not None
            else None,
        )

    def history(self, now: int) -> list[SmsAttempt]:
        with self.connect() as db:
            self._expire(db, now)
            rows = db.execute(
                "SELECT * FROM sms_manual_attempt LEFT JOIN sms_auth_ref USING(id) "
                "ORDER BY created DESC,id DESC LIMIT 50"
            )
            return [self._receipt(row) for row in rows]

    def finish(self, key: UUID, state: Delivery, provider_id: int | None) -> SmsAttempt:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE sms_manual_attempt SET state=?,provider_id=? WHERE id=?",
                (state, provider_id, str(key)),
            )
            return self._attempt(db, key)

    def begin_check(self, key: UUID, now: int) -> tuple[int, StoredSettings]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, key)
            revision, settings = self._read(db)
            if (
                row is None
                or row["provider_id"] is None
                or row["revision"] != revision
                or settings is None
            ):
                raise SmsConflict("sms_delivery_unavailable")
            if row["checked"] is not None and row["checked"] > now - 30:
                raise SmsQuota("sms_delivery_limit")
            db.execute("UPDATE sms_manual_attempt SET checked=? WHERE id=?", (now, str(key)))
            return int(row["provider_id"]), settings

    def record_check(self, key: UUID, code: int) -> SmsAttempt:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            state: Delivery = "unknown"
            if code == 1:
                state = "delivered"
            elif code in {-1, 2, 3, 5, 16, 35, 300, 500}:
                state = "failed"
            elif code in {0, 8, 200, 400}:
                state = "accepted"
            db.execute(
                "UPDATE sms_manual_attempt SET state=?,provider_code=? WHERE id=?",
                (state, code, str(key)),
            )
            return self._attempt(db, key)

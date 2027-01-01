"""Owner-only SMS configuration, diagnostics and bounded manual sends."""

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from sqlite3 import Error as SqliteError
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from services.api.accounts import OwnerProof, _reauth
from services.api.settings import Settings
from services.api.sms_console import (
    ConsoleSettings,
    Purpose,
    SmsAttempt,
    SmsConflict,
    SmsQuota,
    SmsSave,
    SmsStore,
    SmsTest,
    StoredSettings,
    Templates,
    approved_template,
)
from services.api.sms_provider import MeliPayamak, SmsError, SmsProvider

router = APIRouter(prefix="/v1/sms", tags=["sms"])
SECRET_LIMIT = 8192
NO_STORE = {"Cache-Control": "no-store"}
TEST_TEXT = "آزمایش سرویس پیامک SaneTrade"


class SmsSecret(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)
    username: str = Field(pattern=r"^[!-~]{1,128}$")
    api_key: SecretStr
    sender: str | None = Field(default=None, pattern=r"^[0-9]{4,24}$")
    otp_body_id: int | None = Field(default=None, strict=True, gt=0, le=2**31 - 1)

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, key: SecretStr) -> SecretStr:
        raw = key.get_secret_value()
        if not 8 <= len(raw) <= 512 or any(not 33 <= ord(c) <= 126 for c in raw):
            raise ValueError("invalid_sms_secret")
        return key


class SmsStatus(BaseModel):
    provider: str = "MeliPayamak"
    configured: bool
    diagnostics_enabled: bool
    sending_enabled: bool = False
    sms_mfa_enabled: bool = False
    sender: str | None = None
    otp_body_id: int | None = None


class SmsAccountProbe(BaseModel):
    credits: Decimal
    sender_lines: tuple[str, ...] | None = None
    sender_lines_status: str


def load_sms_secret(path: Path | None) -> SmsSecret | None:
    if path is None:
        return None
    try:
        if path.is_symlink() or not path.is_file():
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            if os.name == "posix" and info.st_mode & (stat.S_IWGRP | stat.S_IRWXO):
                return None
            raw = stream.read(SECRET_LIMIT + 1)
            if len(raw) > SECRET_LIMIT:
                return None
        return SmsSecret.model_validate_json(raw)
    except (OSError, ValidationError):
        return None


def _owner_settings(request: Request, response: Response) -> Settings:
    if getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "forbidden", headers=NO_STORE)
    response.headers["Cache-Control"] = "no-store"
    settings: Settings = request.app.state.settings
    return settings


def _store(config: Settings) -> SmsStore | None:
    if config.auth_counter_file is None:
        return None
    return SmsStore(config.auth_counter_file.with_name("sms-owner-console.sqlite3"))


def _required_store(config: Settings) -> SmsStore:
    store = _store(config)
    if store is None:
        raise HTTPException(503, "sms_store_unavailable", headers=NO_STORE)
    return store


@contextmanager
def _operation() -> Iterator[None]:
    try:
        yield
    except SmsQuota as error:
        raise HTTPException(429, str(error), headers=NO_STORE) from None
    except SmsConflict as error:
        raise HTTPException(409, str(error), headers=NO_STORE) from None
    except (InvalidTag, OSError, SqliteError, ValueError):
        raise HTTPException(503, "sms_store_unavailable", headers=NO_STORE) from None


def _legacy(config: Settings) -> StoredSettings | None:
    secret = load_sms_secret(config.sms_credentials_file)
    return (
        StoredSettings(
            username=secret.username,
            api_key=secret.api_key,
            sender=secret.sender,
            templates=Templates(sign_in=secret.otp_body_id),
        )
        if secret is not None
        else None
    )


def _current(config: Settings) -> tuple[int, StoredSettings | None]:
    store = _store(config)
    revision, settings = (0, None) if store is None else store.settings()
    return revision, settings or _legacy(config)


def _public(config: Settings, revision: int, state: StoredSettings | None) -> ConsoleSettings:
    available = _store(config) is not None
    if state is None:
        return ConsoleSettings(
            available=available, external_writes=config.sms_external_writes_enabled
        )
    return ConsoleSettings(
        available=available,
        revision=revision,
        username=state.username,
        key_stored=True,
        sender=state.sender,
        templates=state.templates,
        requested=state.requested,
        enabled_uses={
            "sign_in": config.sms_external_writes_enabled
            and config.sms_sign_in_enabled
            and state.requested.sign_in
            and approved_template(state.templates, "sign_in") is not None,
            "verify_mobile": config.sms_external_writes_enabled
            and config.sms_mobile_verification_enabled
            and approved_template(state.templates, "verify_mobile") is not None,
            "recover_password": config.sms_external_writes_enabled
            and config.sms_password_recovery_enabled
            and state.requested.recover_password
            and approved_template(state.templates, "recover_password") is not None,
        },
        external_writes=config.sms_external_writes_enabled,
    )


def dispatch_auth(
    config: Settings,
    state: StoredSettings,
    provider: SmsProvider,
    purpose: Purpose,
    mobile: str,
    template: int,
    code: str,
) -> None:
    """One explicit, throttled challenge. No secrets or raw phone numbers in owner history."""
    if (
        not config.sms_external_writes_enabled
        or approved_template(state.templates, purpose) != template
    ):
        raise HTTPException(403, "sms_flow_disabled")
    key = uuid4()
    store = _required_store(config)
    with _operation():
        store.reserve_auth(key, mobile, purpose, _now(), state)
    try:
        receipt = provider.send_pattern(mobile, template, (code,))
    except SmsError as error:
        with _operation():
            store.finish(key, "failed" if error.kind == "rejected" else "unknown", None)
        raise
    with _operation():
        store.finish(key, "accepted", receipt.message_id)


def _now() -> int:
    return int(datetime.now(UTC).timestamp())


@router.get("/status", response_model=SmsStatus)
def sms_status(request: Request, response: Response) -> SmsStatus:
    config = _owner_settings(request, response)
    with _operation():
        revision, secret = _current(config)
    return SmsStatus(
        configured=secret is not None,
        diagnostics_enabled=revision > 0 or config.sms_diagnostics_enabled,
        sending_enabled=any(_public(config, revision, secret).enabled_uses.values()),
        sender=secret.sender if secret else None,
        otp_body_id=secret.templates.sign_in if secret else None,
    )


@router.get("/settings", response_model=ConsoleSettings)
def sms_settings(request: Request, response: Response) -> ConsoleSettings:
    config = _owner_settings(request, response)
    with _operation():
        revision, state = _current(config)
    return _public(config, revision, state)


@router.put("/settings", response_model=ConsoleSettings)
def save_sms_settings(body: SmsSave, request: Request, response: Response) -> ConsoleSettings:
    config = _owner_settings(request, response)
    _reauth(request, body)
    with _operation():
        revision, state = _required_store(config).save(body, _legacy(config))
    return _public(config, revision, state)


@router.post("/probe", response_model=SmsAccountProbe)
def sms_probe(
    request: Request, response: Response, body: OwnerProof | None = None
) -> SmsAccountProbe:
    config = _owner_settings(request, response)
    with _operation():
        revision, secret = _current(config)
    if secret is None or not (revision or config.sms_diagnostics_enabled):
        raise HTTPException(409, "sms_diagnostics_disabled", headers=NO_STORE)
    if body is None:
        raise HTTPException(403, "owner_reauth_required", headers=NO_STORE)
    _reauth(request, body)
    provider = MeliPayamak(secret.username, secret.api_key)
    try:
        credits = provider.credit()
    except SmsError as error:
        raise HTTPException(502, "sms_provider_" + error.kind, headers=NO_STORE) from None
    try:
        return SmsAccountProbe(
            credits=credits, sender_lines=provider.sender_lines(), sender_lines_status="available"
        )
    except SmsError as error:
        return SmsAccountProbe(credits=credits, sender_lines_status=error.kind)


@router.get("/history", response_model=list[SmsAttempt])
def sms_history(request: Request, response: Response) -> list[SmsAttempt]:
    config = _owner_settings(request, response)
    with _operation():
        store = _store(config)
        return store.history(_now()) if store else []


@router.post("/test", response_model=SmsAttempt)
def send_sms_test(body: SmsTest, request: Request, response: Response) -> SmsAttempt:
    _owner_settings(request, response)
    raise HTTPException(409, "sms_otp_only", headers=NO_STORE)


@router.post("/history/{attempt_id}/delivery", response_model=SmsAttempt)
def sms_delivery(
    attempt_id: UUID,
    body: OwnerProof,
    request: Request,
    response: Response,
) -> SmsAttempt:
    config = _owner_settings(request, response)
    _reauth(request, body)
    store = _required_store(config)
    with _operation():
        message_id, state = store.begin_check(attempt_id, _now())
    try:
        code = MeliPayamak(state.username, state.api_key).delivery_code(message_id)
    except SmsError as error:
        raise HTTPException(502, "sms_provider_" + error.kind, headers=NO_STORE) from None
    if code < -1:
        raise HTTPException(502, "sms_delivery_provider_unavailable", headers=NO_STORE)
    with _operation():
        return store.record_check(attempt_id, code)

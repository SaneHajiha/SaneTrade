"""Owner-only, read-only SMS diagnostics. Sending requires a separate integration."""

import os
import stat
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from services.api.settings import Settings
from services.api.sms_provider import MeliPayamak, SmsError

router = APIRouter(prefix="/v1/sms", tags=["sms"])
SECRET_LIMIT = 8192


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
        raise HTTPException(403, "forbidden", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    settings: Settings = request.app.state.settings
    return settings


@router.get("/status", response_model=SmsStatus)
def sms_status(request: Request, response: Response) -> SmsStatus:
    config = _owner_settings(request, response)
    secret = load_sms_secret(config.sms_credentials_file)
    return SmsStatus(
        configured=secret is not None,
        diagnostics_enabled=config.sms_diagnostics_enabled,
        sender=secret.sender if secret else None,
        otp_body_id=secret.otp_body_id if secret else None,
    )


@router.post("/probe", response_model=SmsAccountProbe)
def sms_probe(request: Request, response: Response) -> SmsAccountProbe:
    config = _owner_settings(request, response)
    secret = (
        load_sms_secret(config.sms_credentials_file) if config.sms_diagnostics_enabled else None
    )
    if secret is None:
        raise HTTPException(409, "sms_diagnostics_disabled", headers={"Cache-Control": "no-store"})
    provider = MeliPayamak(secret.username, secret.api_key)
    try:
        credits = provider.credit()
    except SmsError as error:
        raise HTTPException(
            502,
            "sms_provider_" + error.kind,
            headers={
                "Cache-Control": "no-store",
            },
        ) from None
    try:
        return SmsAccountProbe(
            credits=credits, sender_lines=provider.sender_lines(), sender_lines_status="available"
        )
    except SmsError as error:
        return SmsAccountProbe(credits=credits, sender_lines_status=error.kind)

"""Opt-in mobile enrollment for existing managed accounts."""

import secrets
import sqlite3
from time import time
from typing import NamedTuple

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, SecretStr

from services.api.accounts import Input, OneTimeCode, Password
from services.api.managed_auth import Accounts, digest, private_state_key
from services.api.settings import Settings
from services.api.sms_admin import _current, _operation
from services.api.sms_challenges import OtpChallenges, OtpThrottled
from services.api.sms_console import StoredSettings
from services.api.sms_provider import MeliPayamak, SmsError, ir_mobile

BASE = "/v1/auth/mobile"
MOBILE_SELF_SERVICE = frozenset({BASE, BASE + "/start", BASE + "/confirm"})
router = APIRouter(prefix=BASE, tags=["authentication"])


class Proof(Input):
    mobile: SecretStr = Field(min_length=10, max_length=24)
    password: Password
    authenticator: OneTimeCode


class Confirmation(Input):
    challenge: SecretStr = Field(min_length=32, max_length=32)
    mobile: SecretStr = Field(min_length=10, max_length=24)
    code: OneTimeCode


class Started(Input):
    challenge: str
    expires_in: int


class MobileStatus(Input):
    verified: bool


class Service(NamedTuple):
    accounts: Accounts
    login: str
    session_digest: str
    settings: StoredSettings
    body_id: int
    otp: OtpChallenges


def _service(request: Request, response: Response) -> Service:
    response.headers["Cache-Control"] = "no-store"
    config: Settings = request.app.state.settings
    principal = getattr(request.state, "managed_principal", None)
    token = getattr(request.state, "managed_token", None)
    accounts: Accounts | None = request.app.state.accounts
    if accounts is None or principal is None or not isinstance(token, str):
        raise HTTPException(403, "managed_session_required")
    if not (config.sms_mobile_verification_enabled and config.sms_external_writes_enabled):
        raise HTTPException(404, "mobile_verification_disabled")
    with _operation():
        _, state = _current(config)
    if state is None or state.templates.verify_mobile is None:
        raise HTTPException(503, "mobile_template_unavailable")
    otp = mobile_otp(accounts)
    with accounts.db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS member_mobile(
                login TEXT PRIMARY KEY REFERENCES member(login), sealed BLOB NOT NULL,
                verified INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS member_mobile_delivery(
                login TEXT PRIMARY KEY REFERENCES member(login), challenge TEXT NOT NULL);
        """)
    return Service(accounts, principal[0], digest(token), state, state.templates.verify_mobile, otp)


def mobile_otp(accounts: Accounts) -> OtpChallenges:
    store = accounts.path.with_suffix(".mobile.sqlite3")
    key_path = accounts.path.with_suffix(".mobile.key")
    if store.exists() and not key_path.is_file():
        raise HTTPException(503, "mobile_otp_key_unavailable")
    otp = OtpChallenges(store, private_state_key(key_path))
    otp.initialize()
    return otp


def _context(service: Service, db: sqlite3.Connection, now: int) -> sqlite3.Row:
    row = service.accounts.row(db, service.login)
    valid_session = db.execute(
        "SELECT 1 FROM member_session WHERE token=? AND login=? AND expires>?",
        (service.session_digest, service.login, now),
    ).fetchone()
    if not valid_session or not row["enabled"] or row["deleted"] or row["seed"] is None:
        raise HTTPException(403, "managed_session_required")
    return row


def _mobile(value: SecretStr) -> str:
    try:
        return ir_mobile(value.get_secret_value())
    except ValueError:
        raise HTTPException(422, "invalid_mobile") from None


@router.get("", response_model=MobileStatus)
def status(request: Request, response: Response) -> MobileStatus:
    service = _service(request, response)
    with service.accounts.db() as db:
        _context(service, db, int(time()))
        found = db.execute("SELECT 1 FROM member_mobile WHERE login=?", (service.login,)).fetchone()
    return MobileStatus(verified=found is not None)


@router.post("/start", response_model=Started, status_code=202)
def start(body: Proof, request: Request, response: Response) -> Started:
    service = _service(request, response)
    now = int(time())
    mobile = _mobile(body.mobile)
    if not service.accounts.attempt(service.login):
        raise HTTPException(429, "try_later")
    with service.accounts.db() as db:
        member = _context(service, db, now)
    if not service.accounts.password_ok(body.password.get_secret_value(), member):
        raise HTTPException(403, "reauth_required")
    with service.accounts.db(write=True) as db:
        current = _context(service, db, now)
        if current["verifier"] != member["verifier"] or current["seed"] != member["seed"]:
            raise HTTPException(403, "reauth_required")
        seed = service.accounts._unseal(service.login, current["seed"])
        counter = service.accounts.counter(seed, body.authenticator.get_secret_value(), now)
        if counter is None or counter <= current["last_counter"]:
            raise HTTPException(403, "reauth_required")
        try:
            challenge = service.otp.reserve(
                account=service.login,
                mobile=mobile,
                purpose="change_mobile",
                now=now,
                address=request.client.host if request.client else "127.0.0.1",
                binding=digest(service.session_digest + str(current["verifier"])),
            )
        except OtpThrottled:
            raise HTTPException(429, "try_later") from None
        db.execute("UPDATE member SET last_counter=? WHERE login=?", (counter, service.login))
        db.execute("DELETE FROM member_mobile_delivery WHERE login=?", (service.login,))
    try:
        MeliPayamak(service.settings.username, service.settings.api_key).send_pattern(
            mobile, service.body_id, (challenge.code,)
        )
    except SmsError:
        raise HTTPException(502, "mobile_sms_unavailable") from None
    with service.accounts.db(write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO member_mobile_delivery VALUES(?,?)",
            (service.login, challenge.challenge_id),
        )
    return Started(challenge=challenge.challenge_id, expires_in=challenge.expires_at - now)


@router.post("/confirm", response_model=MobileStatus)
def confirm(body: Confirmation, request: Request, response: Response) -> MobileStatus:
    service = _service(request, response)
    now = int(time())
    mobile = _mobile(body.mobile)
    with service.accounts.db(write=True) as db:
        member = _context(service, db, now)
        challenge = body.challenge.get_secret_value()
        sent = db.execute(
            "SELECT 1 FROM member_mobile_delivery WHERE login=? AND challenge=?",
            (service.login, challenge),
        ).fetchone()
        if not sent or not service.otp.consume(
            challenge,
            body.code.get_secret_value(),
            account=service.login,
            mobile=mobile,
            binding=digest(service.session_digest + str(member["verifier"])),
            purpose="change_mobile",
            now=now,
        ):
            raise HTTPException(403, "invalid_mobile_challenge")
        nonce = secrets.token_bytes(12)
        aad = f"sanetrade.sms.mobile:{service.login}".encode()
        sealed = nonce + service.accounts.cipher.encrypt(nonce, mobile.encode(), aad)
        db.execute(
            "INSERT OR REPLACE INTO member_mobile VALUES(?,?,?)", (service.login, sealed, now)
        )
        db.execute("DELETE FROM member_mobile_delivery WHERE login=?", (service.login,))
        service.accounts.record(db, service.login, service.login, "mobile_verified")
    return MobileStatus(verified=True)


def send_password_change_alert(config: Settings, accounts: Accounts, login: str) -> None:
    if not (config.sms_security_alerts_enabled and config.sms_external_writes_enabled):
        return
    try:
        _, state = _current(config)
        if (
            state is None
            or not state.requested.notifications
            or state.templates.security_alert is None
        ):
            return
        now = int(time())
        with accounts.db(write=True) as db:
            row = db.execute(
                "SELECT sealed FROM member_mobile JOIN member USING(login) "
                "WHERE login=? AND enabled AND NOT deleted",
                (login,),
            ).fetchone()
            sent = db.execute(
                "SELECT 1 FROM member_audit WHERE login=? AND event='sms_security_alert_attempt' "
                "AND at>? LIMIT 1",
                (login, now - 3600),
            ).fetchone()
            if not row or sent:
                return
            sealed = row["sealed"]
            aad = f"sanetrade.sms.mobile:{login}".encode()
            number = accounts.cipher.decrypt(sealed[:12], sealed[12:], aad).decode()
            accounts.record(db, login, login, "sms_security_alert_attempt")
        MeliPayamak(state.username, state.api_key).send_pattern(
            number, state.templates.security_alert, ("تغییر رمز عبور",)
        )
    except (InvalidTag, OSError, SmsError, ValueError, sqlite3.Error):
        # A provider or private-store failure cannot change the completed password reset.
        return

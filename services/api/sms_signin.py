"""Default-off SMS sign-in and password recovery for verified managed accounts."""

import sqlite3
from time import time
from typing import Literal

from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import Field, SecretStr

from services.api.accounts import Input, LoginName, OneTimeCode, Password
from services.api.auth import LoginResult, password_verifier
from services.api.managed_auth import SESSION_SECONDS, Accounts, digest
from services.api.notification_security import record_security
from services.api.settings import Settings
from services.api.sms_admin import _current, _operation
from services.api.sms_challenges import OtpThrottled
from services.api.sms_console import StoredSettings, approved_template
from services.api.sms_mobile import Started, mobile_otp
from services.api.sms_provider import MeliPayamak, SmsError

BASE = "/v1/auth/sms"
type Flow = Literal["sign_in", "recover_password"]
SMS_AUTH_PATHS = frozenset(
    {
        BASE + "/options",
        *(
            f"{BASE}/{flow}/{step}"
            for flow in ("sign_in", "recover_password")
            for step in ("start", "finish")
        ),
    }
)
router = APIRouter(prefix=BASE, tags=["authentication"])


class Options(Input):
    sign_in: bool
    recover_password: bool


class Factor(Input):
    login: LoginName
    proof: SecretStr = Field(min_length=1, max_length=128)


class Completion(Factor):
    challenge: SecretStr = Field(min_length=32, max_length=32)
    code: OneTimeCode
    new_password: Password | None = None


def _enabled(config: Settings, state: StoredSettings | None, flow: Flow) -> int | None:
    if not config.sms_external_writes_enabled or state is None:
        return None
    if flow == "sign_in" and config.sms_sign_in_enabled and state.requested.sign_in:
        return approved_template(state.templates, "sign_in")
    if (
        flow == "recover_password"
        and config.sms_password_recovery_enabled
        and state.requested.recover_password
    ):
        return approved_template(state.templates, "recover_password")
    return None


def _settings(request: Request) -> tuple[Settings, StoredSettings | None]:
    config: Settings = request.app.state.settings
    if config.sms_external_writes_enabled and (
        config.sms_sign_in_enabled or config.sms_password_recovery_enabled
    ):
        with _operation():
            return config, _current(config)[1]
    return config, None


def _service(request: Request, flow: Flow) -> tuple[Settings, Accounts, StoredSettings, int]:
    config, state = _settings(request)
    accounts: Accounts | None = request.app.state.accounts
    template = _enabled(config, state, flow)
    if accounts is None or state is None or template is None:
        raise HTTPException(404, "sms_flow_disabled")
    return config, accounts, state, template


def _account(db: sqlite3.Connection, login: str) -> sqlite3.Row | None:
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='member_mobile'"
    ).fetchone()
    if not exists:
        return None
    row: sqlite3.Row | None = db.execute(
        "SELECT member.*, member_mobile.sealed, member_mobile.verified "
        "FROM member JOIN member_mobile USING(login) "
        "WHERE login=? AND enabled AND NOT deleted AND seed IS NOT NULL",
        (login,),
    ).fetchone()
    return row


def _proof(accounts: Accounts, row: sqlite3.Row | None, body: Factor, flow: Flow) -> bool:
    proof = body.proof.get_secret_value()
    if flow == "sign_in":
        return accounts.password_ok(proof, row)
    return row is not None and _counter(accounts, row, body) is not None


def _counter(accounts: Accounts, row: sqlite3.Row, body: Factor) -> int | None:
    counter = accounts.counter(
        accounts._unseal(body.login, row["seed"]), body.proof.get_secret_value(), int(time())
    )
    return counter if counter is not None and counter > row["last_counter"] else None


def _destination(accounts: Accounts, row: sqlite3.Row, login: str) -> str:
    sealed = row["sealed"]
    try:
        return accounts.cipher.decrypt(
            sealed[:12], sealed[12:], f"sanetrade.sms.mobile:{login}".encode()
        ).decode()
    except (InvalidTag, ValueError):
        raise HTTPException(503, "mobile_otp_key_unavailable") from None


def _binding(row: sqlite3.Row) -> str:
    return digest(f"{row['verifier']}:{row['seed'].hex()}:{row['sealed'].hex()}")


@router.get("/options", response_model=Options)
def options(request: Request, response: Response) -> Options:
    response.headers["Cache-Control"] = "no-store"
    config, state = _settings(request)
    return Options(
        sign_in=_enabled(config, state, "sign_in") is not None,
        recover_password=_enabled(config, state, "recover_password") is not None,
    )


@router.post("/{flow}/start", response_model=Started, status_code=202)
def start(body: Factor, flow: Flow, request: Request, response: Response) -> Started:
    response.headers["Cache-Control"] = "no-store"
    _, accounts, state, template = _service(request, flow)
    if not accounts.attempt(body.login):
        raise HTTPException(429, "try_later")
    with accounts.db() as db:
        row = _account(db, body.login)
    if not _proof(accounts, row, body, flow) or row is None:
        raise HTTPException(403, "invalid_credentials")
    mobile = _destination(accounts, row, body.login)
    now = int(time())
    try:
        challenge = mobile_otp(accounts).reserve(
            account=body.login,
            mobile=mobile,
            purpose=flow,
            binding=_binding(row),
            address=request.client.host if request.client else "127.0.0.1",
            now=now,
        )
    except OtpThrottled:
        raise HTTPException(429, "try_later") from None
    try:
        MeliPayamak(state.username, state.api_key).send_pattern(mobile, template, (challenge.code,))
    except SmsError:
        raise HTTPException(502, "mobile_sms_unavailable") from None
    return Started(challenge=challenge.challenge_id, expires_in=challenge.expires_at - now)


@router.post("/{flow}/finish", response_model=LoginResult | None)
def finish(
    body: Completion,
    flow: Flow,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
) -> LoginResult | Response:
    from services.api.main import SESSION_COOKIE

    config, accounts, _, _ = _service(request, flow)
    if (flow == "recover_password") != (body.new_password is not None):
        raise HTTPException(422, "invalid_recovery_form")
    if not accounts.attempt(body.login):
        raise HTTPException(429, "try_later")
    with accounts.db() as db:
        prior = _account(db, body.login)
    if not _proof(accounts, prior, body, flow) or prior is None:
        raise HTTPException(403, "invalid_credentials")
    verifier = None
    if body.new_password is not None:
        if not accounts.work.acquire(blocking=False):
            raise HTTPException(429, "try_later")
        try:
            verifier = password_verifier(body.new_password.get_secret_value(), prior["salt"])
        finally:
            accounts.work.release()
    otp = mobile_otp(accounts)
    with accounts.db(write=True) as db:
        current = _account(db, body.login)
        if current is None or _binding(current) != _binding(prior):
            raise HTTPException(403, "invalid_credentials")
        counter = _counter(accounts, current, body) if flow == "recover_password" else None
        if flow == "recover_password" and counter is None:
            raise HTTPException(403, "invalid_credentials")
        if not otp.consume(
            body.challenge.get_secret_value(),
            body.code.get_secret_value(),
            account=body.login,
            purpose=flow,
            mobile=_destination(accounts, current, body.login),
            binding=_binding(current),
            now=int(time()),
        ):
            raise HTTPException(403, "invalid_mobile_challenge")
        if flow == "recover_password":
            db.execute(
                "UPDATE member SET verifier=?,last_counter=? WHERE login=?",
                (verifier, counter, body.login),
            )
            accounts.revoke_all(db, body.login)
            accounts.record(db, body.login, body.login, "sms_password_recovery")
        else:
            token, role = accounts.issue_session(db, body.login, str(current["role"]), "sms_login")
    if config.notification_security_events_enabled:
        background_tasks.add_task(
            record_security,
            request.app.state.engine,
            "SECURITY_PASSWORD_CHANGED" if flow == "recover_password" else "SECURITY_LOGIN",
        )
    if flow == "recover_password":
        return Response(
            status_code=204,
            headers={"Cache-Control": "no-store"},
        )
    response.headers["Cache-Control"] = "no-store"
    if config.production_sessions:
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_SECONDS,
            secure=True,
            httponly=True,
            samesite="strict",
            path="/",
        )
    return LoginResult(
        access_token="" if config.production_sessions else token,
        expires_in=SESSION_SECONDS,
        role=role,
    )

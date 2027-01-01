"""Managed account administration and self-service enrollment."""

from base64 import b64encode
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from re import fullmatch
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr
from segno import make_qr
from sqlalchemy import Connection, Engine, text
from starlette.background import BackgroundTask

from services.api.audit import append_event
from services.api.auth import Auth, LoginBody
from services.api.managed_auth import Account, Accounts, MemberSession, Permission, SecurityEvent
from services.api.notification_security import record_security
from services.api.sms_provider import ir_mobile
from services.api.workspace_signals import SignalDocument

router = APIRouter(prefix="/v1/auth")
type LoginName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,47}$")]
type Password = Annotated[SecretStr, Field(min_length=15, max_length=128)]


def _validate_code(code: SecretStr) -> SecretStr:
    if not fullmatch(r"[0-9]{6}", code.get_secret_value()):
        raise ValueError("Invalid TOTP format")
    return code


type OneTimeCode = Annotated[SecretStr, AfterValidator(_validate_code)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, str_strip_whitespace=False)


class UserDetails(Input):
    mobile: SecretStr | None = Field(default=None, max_length=24)

    def normalized_mobile(self) -> str | None:
        value = self.mobile.get_secret_value().strip() if self.mobile else ""
        if not value:
            return None
        try:
            return ir_mobile(value)
        except ValueError:
            raise HTTPException(422, "invalid_mobile") from None

    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    role: LoginName = "viewer"


class CreateUser(UserDetails):
    login: LoginName
    password: Password


class UpdateUser(UserDetails):
    cancel_pending: bool = False
    enabled: bool
    recipient_id: UUID | None


class OwnerProof(Input):
    owner_password: SecretStr = Field(min_length=1, max_length=128)
    owner_code: OneTimeCode


class ResetUser(OwnerProof):
    password: Password


class ResearchProof(OwnerProof):
    signal_id: UUID
    max_deviation_ticks: int = Field(strict=True, ge=0, le=10**6)
    ttl_seconds: int = Field(strict=True, ge=1, le=300)


class IssuedResearchProof(BaseModel):
    token: str
    expires_at: datetime


class ResearchAcknowledgment(Input):
    token: SecretStr = Field(min_length=113, max_length=113)
    signal_id: UUID
    observed_ticks: int = Field(strict=True, gt=0, le=10**9)


class Activation(BaseModel):
    code: str


class StartEnrollment(Input):
    login: LoginName
    password: Password
    new_password: Password
    activation: SecretStr = Field(min_length=32, max_length=32)


class Enrollment(BaseModel):
    challenge: str
    qr_png: str
    manual_setup: str


class ConfirmEnrollment(Input):
    login: LoginName
    challenge: SecretStr = Field(min_length=43, max_length=43)
    code: OneTimeCode


class Recovery(BaseModel):
    codes: list[str]


class ChangePassword(Input):
    password: Password
    new_password: Password
    code: OneTimeCode


class RoleAccess(Input):
    permissions: set[Permission]


class RecipientOption(BaseModel):
    id: UUID
    name: str


def _store(request: Request) -> Accounts:
    accounts: Accounts | None = request.app.state.accounts
    if accounts is None:
        raise HTTPException(404, "managed_accounts_disabled")
    return accounts


def _owner(request: Request) -> str:
    subject = getattr(request.state, "verified_subject", None)
    if getattr(request.state, "verified_role", None) != "owner" or not isinstance(subject, str):
        raise HTTPException(403, "forbidden")
    return subject


def _reauth(request: Request, proof: OwnerProof) -> str:
    owner = _owner(request)
    auth: Auth = request.app.state.auth
    result = auth.login(
        LoginBody(login=owner, password=proof.owner_password, code=proof.owner_code)
    )
    if result is None:
        raise HTTPException(403, "owner_reauth_failed")
    auth.revoke(result.access_token)
    return owner


def _research_engine(request: Request) -> Engine:
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise HTTPException(503, "database_unconfigured")
    return engine


def _active_research_signal(conn: Connection, key: UUID) -> tuple[SignalDocument, datetime]:
    document = conn.scalar(
        text("SELECT document FROM workspace_signals WHERE id=:key FOR SHARE"), {"key": key}
    )
    if document is None:
        raise HTTPException(404, "signal_missing")
    signal = SignalDocument.model_validate(document)
    superseded = conn.scalar(
        text("SELECT 1 FROM workspace_signals WHERE supersedes=:key LIMIT 1"), {"key": key}
    )
    now = datetime.now(UTC)
    if superseded or not signal.available_at <= now < signal.expires_at:
        raise HTTPException(409, "research_signal_inactive")
    return signal, now


def _research_digest(signal: SignalDocument, key: UUID) -> str:
    return sha256(f"{key}:{signal.model_dump_json()}".encode()).hexdigest()


@router.post("/research-proofs/issue", status_code=201, response_model=IssuedResearchProof)
def issue_research_proof(request: Request, body: ResearchProof) -> IssuedResearchProof:
    store = _store(request).research_approvals
    owner = _reauth(request, body)
    with _research_engine(request).begin() as conn:
        signal, now = _active_research_signal(conn, body.signal_id)
        expires = min(int(signal.expires_at.timestamp()), int(now.timestamp()) + body.ttl_seconds)
        if expires <= int(now.timestamp()):
            raise HTTPException(409, "research_signal_inactive")
        token = store.issue(
            owner,
            _research_digest(signal, body.signal_id),
            signal.entry_ticks,
            body.max_deviation_ticks,
            expires,
            int(now.timestamp()),
        )
        append_event(
            conn, "workspace.signal.research_proof_issued", {"signal_id": str(body.signal_id)}
        )
    return IssuedResearchProof(token=token, expires_at=datetime.fromtimestamp(expires, UTC))


@router.post("/research-proofs/consume", status_code=204)
def acknowledge_research(request: Request, body: ResearchAcknowledgment) -> Response:
    owner = _owner(request)
    store = _store(request).research_approvals
    with _research_engine(request).begin() as conn:
        signal, now = _active_research_signal(conn, body.signal_id)
        if not store.consume(
            body.token.get_secret_value(),
            owner,
            _research_digest(signal, body.signal_id),
            body.observed_ticks,
            int(now.timestamp()),
        ):
            raise HTTPException(409, "research_proof_unavailable")
        append_event(
            conn, "workspace.signal.research_acknowledged", {"signal_id": str(body.signal_id)}
        )
    return Response(status_code=204)


@router.get("/users", response_model=list[Account])
def users(request: Request) -> list[Account]:
    _owner(request)
    return _store(request).list_accounts()


@router.post("/users", response_model=Activation, status_code=201)
def create(request: Request, body: CreateUser) -> Activation:
    owner = _owner(request)
    return Activation(
        code=_store(request).create(
            body.login,
            body.name,
            body.description,
            body.role,
            body.password.get_secret_value(),
            owner,
            mobile=body.normalized_mobile(),
        )
    )


@router.put("/users/{login}", response_model=Account)
def update(request: Request, login: LoginName, body: UpdateUser) -> Account:
    owner = _owner(request)
    account = _store(request)
    if body.recipient_id is not None:
        engine: Engine | None = request.app.state.engine
        if engine is None:
            raise HTTPException(503, "database_unconfigured")
        with engine.connect() as conn:
            valid = conn.scalar(
                text("SELECT id FROM notification_recipient WHERE id=:key AND deleted_at IS NULL"),
                {"key": body.recipient_id},
            )
            if valid is None:
                raise HTTPException(404, "recipient_missing")
    mobile = body.normalized_mobile()
    if body.cancel_pending and mobile:
        raise HTTPException(422, "conflicting_mobile_change")
    return account.change(
        login,
        owner,
        name=body.name,
        description=body.description,
        role=body.role,
        enabled=body.enabled,
        mobile=mobile,
        cancel_pending=body.cancel_pending,
        recipient_id=str(body.recipient_id) if body.recipient_id else None,
    )


@router.delete("/users/{login}", status_code=204)
def delete(request: Request, login: LoginName) -> Response:
    _store(request).delete(login, _owner(request))
    return Response(status_code=204)


@router.post("/users/{login}/reset", response_model=Activation)
def reset(request: Request, login: LoginName, body: ResetUser) -> Activation:
    owner = _reauth(request, body)
    return Activation(code=_store(request).reset(login, owner, body.password.get_secret_value()))


@router.get("/users/{login}/sessions", response_model=list[MemberSession])
def sessions(request: Request, login: LoginName) -> list[MemberSession]:
    _owner(request)
    return _store(request).sessions(login)


@router.delete("/users/{login}/sessions/{key}", status_code=204)
def revoke(request: Request, login: LoginName, key: str) -> Response:
    owner = _owner(request)
    if not _store(request).revoke(login, key, owner):
        raise HTTPException(404, "session_missing")
    return Response(status_code=204)


@router.get("/users/{login}/events", response_model=list[SecurityEvent])
def events(request: Request, login: LoginName) -> list[SecurityEvent]:
    _owner(request)
    return _store(request).events(login)


@router.get("/roles", response_model=dict[str, frozenset[Permission]])
def roles(request: Request) -> dict[str, frozenset[Permission]]:
    _owner(request)
    return _store(request).roles()


@router.put("/roles/{role}", status_code=204)
def save_role(request: Request, role: LoginName, body: RoleAccess) -> Response:
    _store(request).save_role(role, body.permissions, _owner(request))
    return Response(status_code=204)


@router.get("/recipient-options", response_model=list[RecipientOption])
def recipients(request: Request) -> list[RecipientOption]:
    _owner(request)
    _store(request)
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise HTTPException(503, "database_unconfigured")
    with engine.connect() as conn:
        return [
            RecipientOption(id=row.id, name=row.name)
            for row in conn.execute(
                text(
                    "SELECT id,name FROM notification_recipient WHERE deleted_at IS NULL "
                    "ORDER BY name"
                )
            )
        ]


@router.post("/enrollment/start", response_model=Enrollment)
def start(request: Request, body: StartEnrollment) -> Enrollment:
    token, uri = _store(request).begin(
        body.login,
        body.password.get_secret_value(),
        body.new_password.get_secret_value(),
        body.activation.get_secret_value(),
    )
    png = BytesIO()
    make_qr(uri).save(png, kind="png", scale=5, border=4)
    return Enrollment(challenge=token, qr_png=b64encode(png.getvalue()).decode(), manual_setup=uri)


@router.post("/enrollment/confirm", response_model=Recovery)
def confirm(request: Request, body: ConfirmEnrollment) -> Recovery:
    return Recovery(
        codes=_store(request).finish(
            body.login,
            body.challenge.get_secret_value(),
            body.code.get_secret_value(),
        )
    )


@router.post("/change-password", status_code=204)
def change_password(request: Request, body: ChangePassword) -> Response:
    principal = getattr(request.state, "managed_principal", None)
    if principal is None:
        raise HTTPException(403, "forbidden")
    accounts = _store(request)
    accounts.update_password(
        principal[0],
        body.password.get_secret_value(),
        body.new_password.get_secret_value(),
        body.code.get_secret_value(),
    )
    state = request.app.state
    if state.settings.notification_security_events_enabled:
        return Response(
            status_code=204,
            background=BackgroundTask(record_security, state.engine, "SECURITY_PASSWORD_CHANGED"),
        )
    return Response(status_code=204)

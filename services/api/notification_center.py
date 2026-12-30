"""Owner selections for provisioned destinations, with no transport capability."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, Engine, text

from services.api.audit import append_event

router = APIRouter(prefix="/v1/workspace/notifications")


class ChannelPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fallback_to_other: bool = False
    security_login: bool = False
    security_login_anomaly: bool = Field(default=False, exclude_if=lambda value: not value)
    security_password_changed: bool = False
    quiet_hours: "QuietHours | None" = None
    mt5_disconnect: bool = False
    recorder_stale: bool = False
    transfer_failure: bool = False
    disk_low: bool = False
    core_failure: bool = False
    enabled: bool = False
    daily_health_tehran: str | None = Field(
        default=None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
    )
    weekly_health: "WeeklyHealth | None" = None


class QuietHours(BaseModel):
    model_config = ConfigDict(extra="forbid")
    starts: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    ends: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    def contains(self, local_time: str) -> bool:
        if self.starts < self.ends:
            return self.starts <= local_time < self.ends
        return local_time >= self.starts or local_time < self.ends

    @model_validator(mode="after")
    def distinct(self) -> "QuietHours":
        if self.starts == self.ends:
            raise ValueError("Quiet hours require distinct endpoints")
        return self


class WeeklyHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weekday: int = Field(ge=0, le=6)
    tehran_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class NotificationPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(default=0, ge=0)
    bale: ChannelPreferences = Field(default_factory=ChannelPreferences)
    telegram: ChannelPreferences = Field(default_factory=ChannelPreferences)
    dispatch: Literal["INACTIVE", "ARMED"] = "INACTIVE"
    activation_available: bool = False

    @model_validator(mode="after")
    def standby(self) -> "NotificationPreferences":
        for primary, other in ((self.bale, self.telegram), (self.telegram, self.bale)):
            if primary.fallback_to_other and (not primary.enabled or other.enabled):
                raise ValueError("Fallback requires one enabled primary and one standby")
        return self


class DeliveryRecord(BaseModel):
    channel: Literal["bale", "telegram"]
    incident: str
    state: Literal["queued", "sending", "sent", "expired", "failed", "unknown"]
    attempts: int = Field(ge=0)
    created_at: datetime | None = None


class DeliveryHistory(BaseModel):
    records: list[DeliveryRecord] = Field(max_length=100)


class PrivateDetail(DeliveryRecord):
    detail_id: UUID
    expires_at: AwareDatetime


class HistoryProjection(DeliveryHistory):
    details: list[PrivateDetail] = Field(default_factory=list, max_length=100)


def _owner(request: Request) -> Engine:
    if getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "workspace_forbidden")
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise HTTPException(503, "database_unconfigured")
    return engine


def load_preferences(conn: Connection) -> NotificationPreferences:
    saved = conn.execute(
        text("SELECT revision, document FROM notification_preferences WHERE singleton")
    ).one_or_none()
    return (
        NotificationPreferences.model_validate({**saved.document, "revision": saved.revision})
        if saved is not None
        else NotificationPreferences()
    )


def status(request: Request, prefs: NotificationPreferences) -> NotificationPreferences:
    settings = request.app.state.settings
    available = bool(settings.notification_activation_enabled)
    dispatch = (
        "ARMED"
        if available
        and settings.notification_automatic_enabled
        and (prefs.bale.enabled or prefs.telegram.enabled)
        else "INACTIVE"
    )
    return prefs.model_copy(update={"activation_available": available, "dispatch": dispatch})


@router.get("", response_model=NotificationPreferences)
def selections(request: Request) -> NotificationPreferences:
    with _owner(request).connect() as conn:
        return status(request, load_preferences(conn))


@router.get("/history", response_model=DeliveryHistory)
def delivery_history(request: Request) -> DeliveryHistory:
    _owner(request)
    return DeliveryHistory(records=_read_history(request).records)


def _read_history(request: Request) -> HistoryProjection:
    path: Path | None = request.app.state.settings.notification_history_file
    if path is None or not path.is_file():
        return HistoryProjection(records=[])
    try:
        with path.open("rb") as stream:
            data = stream.read(65537)
        if len(data) > 65536:
            raise ValueError
        return HistoryProjection.model_validate_json(data)
    except (OSError, ValueError):
        raise HTTPException(503, "notification_history_unavailable") from None


@router.get("/history/{identifier}", response_model=PrivateDetail)
def delivery_detail(identifier: UUID, request: Request, response: Response) -> PrivateDetail:
    _owner(request)
    if request.app.state.settings.notification_detail_links_enabled:
        now = datetime.now(UTC)
        for record in _read_history(request).details:
            if record.detail_id == identifier and record.expires_at > now:
                response.headers["Cache-Control"] = "no-store"
                return record
    raise HTTPException(404, "notification_detail_expired", headers={"Cache-Control": "no-store"})


@router.put("", response_model=NotificationPreferences)
def update_selections(request: Request, body: NotificationPreferences) -> NotificationPreferences:
    with _owner(request).begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(239009)"))
        current = load_preferences(conn)
        body = body.model_copy(update={"activation_available": False, "dispatch": "INACTIVE"})
        if body.revision != current.revision:
            raise HTTPException(409, "notification_preference_conflict")
        if body == current:
            return status(request, current)
        if (
            any(
                (new.enabled and not old.enabled)
                or (new.fallback_to_other and not old.fallback_to_other)
                for new, old in ((body.bale, current.bale), (body.telegram, current.telegram))
            )
            and not request.app.state.settings.notification_activation_enabled
        ):
            raise HTTPException(409, "notification_activation_unavailable")
        conn.execute(
            text("""
                INSERT INTO notification_preferences (singleton, revision, document)
                VALUES (true, :revision, CAST(:document AS jsonb))
                ON CONFLICT (singleton) DO UPDATE SET revision=EXCLUDED.revision,
                    document=EXCLUDED.document
            """),
            {
                "revision": current.revision + 1,
                "document": body.model_dump_json(
                    exclude={"revision", "dispatch", "activation_available"}
                ),
            },
        )
        append_event(conn, "workspace.notification.preferences", {"revision": current.revision + 1})
        return status(request, load_preferences(conn))

"""Owner selections for provisioned destinations, with no transport capability."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text

from services.api.audit import append_event

router = APIRouter(prefix="/v1/workspace/notifications")


class ChannelPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mt5_disconnect: bool = False
    recorder_stale: bool = False
    transfer_failure: bool = False
    disk_low: bool = False
    daily_health_tehran: str | None = Field(
        default=None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
    )


class NotificationPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(default=0, ge=0)
    bale: ChannelPreferences = Field(default_factory=ChannelPreferences)
    telegram: ChannelPreferences = Field(default_factory=ChannelPreferences)
    dispatch: Literal["INACTIVE"] = "INACTIVE"


def _owner(request: Request) -> Engine:
    if getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "workspace_forbidden")
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise HTTPException(503, "database_unconfigured")
    return engine


def _load(conn: Connection) -> NotificationPreferences:
    saved = conn.execute(
        text("SELECT revision, document FROM notification_preferences WHERE singleton")
    ).one_or_none()
    return (
        NotificationPreferences.model_validate({**saved.document, "revision": saved.revision})
        if saved is not None
        else NotificationPreferences()
    )


@router.get("", response_model=NotificationPreferences)
def selections(request: Request) -> NotificationPreferences:
    with _owner(request).connect() as conn:
        return _load(conn)


@router.put("", response_model=NotificationPreferences)
def update_selections(request: Request, body: NotificationPreferences) -> NotificationPreferences:
    with _owner(request).begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(239009)"))
        current = _load(conn)
        if body.revision != current.revision:
            raise HTTPException(409, "notification_preference_conflict")
        if body == current:
            return current
        conn.execute(
            text("""
                INSERT INTO notification_preferences (singleton, revision, document)
                VALUES (true, :revision, CAST(:document AS jsonb))
                ON CONFLICT (singleton) DO UPDATE SET revision=EXCLUDED.revision,
                    document=EXCLUDED.document
            """),
            {
                "revision": current.revision + 1,
                "document": body.model_dump_json(exclude={"revision", "dispatch"}),
            },
        )
        append_event(conn, "workspace.notification.preferences", {"revision": current.revision + 1})
        return _load(conn)

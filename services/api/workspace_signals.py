"""Versioned, append-only research signal observations."""

from datetime import datetime, timedelta
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

from services.api.audit import append_event


class SignalDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"
    side: Literal["LONG", "SHORT"]
    entry_ticks: int = Field(gt=0, le=10**9)
    stop_ticks: int = Field(gt=0, le=10**9)
    target_ticks: int = Field(gt=0, le=10**9)
    available_at: AwareDatetime
    expires_at: AwareDatetime
    supersedes: UUID | None = None
    # Preserve the signed representation of every pre-existing private record.
    share_scanner: bool = Field(default=False, strict=True, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not timedelta() < self.expires_at - self.available_at <= timedelta(days=1):
            raise ValueError("Invalid signal lifetime")
        if (
            self.side == "LONG"
            and not self.stop_ticks < self.entry_ticks < self.target_ticks
            or self.side == "SHORT"
            and not self.target_ticks < self.entry_ticks < self.stop_ticks
        ):
            raise ValueError("Invalid directional bounds")
        return self


class SignalRecord(SignalDocument):
    id: UUID
    status: Literal["ACTIVE", "EXPIRED", "SUPERSEDED"]


class SignalConflict(ValueError):
    pass


def publish(conn: Connection, value: SignalDocument, now: datetime) -> SignalRecord:
    if not value.available_at <= now < value.expires_at:
        raise SignalConflict("Signal is unavailable or expired")
    if value.supersedes is not None:
        previous = conn.scalar(
            text("SELECT document FROM workspace_signals WHERE id=:id FOR UPDATE"),
            {"id": value.supersedes},
        )
        if previous is None:
            raise SignalConflict("Previous signal is missing")
        prior = SignalDocument.model_validate(previous)
        if value.available_at < prior.available_at or (
            value.side,
            value.entry_ticks,
            value.stop_ticks,
            value.target_ticks,
        ) == (prior.side, prior.entry_ticks, prior.stop_ticks, prior.target_ticks):
            raise SignalConflict("Supersession requires a later observation and changed bounds")
    key = uuid4()
    accepted = conn.execute(
        text("""
            INSERT INTO workspace_signals (id,supersedes,document,expires_at)
            VALUES (:id,:parent,CAST(:document AS jsonb),:expires)
            ON CONFLICT (supersedes) DO NOTHING RETURNING id
        """),
        {
            "id": key,
            "parent": value.supersedes,
            "document": value.model_dump_json(),
            "expires": value.expires_at,
        },
    ).scalar_one_or_none()
    if accepted is None:
        raise SignalConflict("Signal was already superseded")
    append_event(conn, "workspace.signal.publish", {"id": str(key)})
    return SignalRecord(id=key, status="ACTIVE", **value.model_dump())


def signals_as_of(
    conn: Connection, now: datetime, *, delegated: bool = False
) -> list[SignalRecord]:
    return [
        SignalRecord(id=row.id, status=row.status, **row.document)
        for row in conn.execute(
            text("""
                SELECT s.id, CASE WHEN :delegated THEN s.document - 'supersedes'
                    ELSE s.document END AS document,
                       CASE WHEN EXISTS (SELECT 1 FROM workspace_signals n
                                         WHERE n.supersedes=s.id AND n.created_at <= :now)
                       THEN 'SUPERSEDED' WHEN s.expires_at <= :now THEN 'EXPIRED'
                       ELSE 'ACTIVE' END AS status
                FROM workspace_signals s WHERE s.created_at <= :now
                  AND (NOT :delegated OR s.document->'share_scanner' = 'true'::jsonb)
                ORDER BY s.created_at DESC,s.id LIMIT 50
            """),
            {"now": now, "delegated": delegated},
        )
    ]

"""Privacy-minimal security events for explicitly enabled owner destinations."""

from datetime import datetime, timedelta
from logging import getLogger
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from services.api.audit import append_event

type SecurityKind = Literal["SECURITY_LOGIN", "SECURITY_PASSWORD_CHANGED"]
ACTION = "workspace.notification.security"
KINDS: frozenset[SecurityKind] = frozenset({"SECURITY_LOGIN", "SECURITY_PASSWORD_CHANGED"})


def record_security(engine: Engine | None, kind: SecurityKind) -> None:
    if engine is None:
        return
    try:
        with engine.begin() as conn:
            append_event(conn, ACTION, {"kind": kind})
    except (SQLAlchemyError, RuntimeError):
        getLogger(__name__).warning("Could not record a security notification event")


def recent_security(engine: Engine, now: datetime) -> tuple[tuple[UUID, SecurityKind], ...]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
            SELECT id, payload->>'kind' AS kind FROM audit_events
            WHERE action=:action AND occurred_at>:since AND occurred_at<=:now
            ORDER BY occurred_at DESC,id LIMIT 200
            """),
            {"action": ACTION, "now": now, "since": now - timedelta(minutes=5)},
        )
        return tuple((row.id, cast(SecurityKind, row.kind)) for row in rows if row.kind in KINDS)

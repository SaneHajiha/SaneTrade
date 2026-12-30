"""Privacy-minimal security events for explicitly enabled owner destinations."""

from datetime import datetime, timedelta
from logging import getLogger
from sqlite3 import Error as SQLiteError
from time import time
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from services.api.audit import append_event
from services.api.managed_auth import Accounts

type SecurityKind = Literal["SECURITY_LOGIN", "SECURITY_PASSWORD_CHANGED", "SECURITY_LOGIN_ANOMALY"]
ACTION = "workspace.notification.security"
KINDS: frozenset[SecurityKind] = frozenset(
    {"SECURITY_LOGIN", "SECURITY_PASSWORD_CHANGED", "SECURITY_LOGIN_ANOMALY"}
)


def record_security(engine: Engine | None, kind: SecurityKind) -> None:
    if engine is None:
        return
    try:
        with engine.begin() as conn:
            if kind == "SECURITY_LOGIN_ANOMALY":
                conn.execute(text("SELECT pg_advisory_xact_lock(239019)"))
                if conn.scalar(
                    text("""
                    SELECT EXISTS(SELECT 1 FROM audit_events WHERE action=:action
                    AND payload->>'kind'=:kind AND occurred_at>now()-interval '5 minutes')
                    """),
                    {"action": ACTION, "kind": kind},
                ):
                    return
            append_event(conn, ACTION, {"kind": kind})
    except (SQLAlchemyError, RuntimeError):
        getLogger(__name__).warning("Could not record a security notification event")


def suspicious_managed_login(accounts: Accounts, login: str, now: int) -> bool:
    """Three recent failures after the most recent success on an enrolled account."""
    with accounts.db() as db:
        events = db.execute(
            """
            SELECT audit.event FROM member_audit audit JOIN member account USING(login)
            WHERE audit.login=? AND account.enabled AND NOT account.deleted
              AND account.seed IS NOT NULL
              AND audit.at>? AND audit.at<=?
              AND audit.event IN ('login_failed','login','recovery_login','sms_login')
            ORDER BY audit.id DESC LIMIT 3
            """,
            (login, now - 300, now),
        ).fetchall()
    return len(events) == 3 and all(row[0] == "login_failed" for row in events)


def report_suspicious_login(engine: Engine | None, accounts: Accounts, login: str) -> None:
    try:
        if engine is not None and suspicious_managed_login(accounts, login, int(time())):
            record_security(engine, "SECURITY_LOGIN_ANOMALY")
    except SQLiteError:
        getLogger(__name__).warning("Could not check the private login audit")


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

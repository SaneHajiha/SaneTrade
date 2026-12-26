"""Serialized, tamper-evident audit append operations."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Connection, text


def _event_hash(
    index: int,
    previous: str | None,
    event_id: UUID,
    actor_id: UUID | None,
    action: str,
    at: datetime,
    payload: object,
) -> str:
    record = {
        "index": index,
        "previous": previous,
        "id": str(event_id),
        "actor": str(actor_id) if actor_id is not None else None,
        "action": action,
        "occurred_at": at.astimezone(UTC).isoformat(timespec="microseconds"),
        "payload": payload,
        "version": 1,
    }
    data = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def append_event(
    conn: Connection, action: str, payload: dict[str, object], *, actor_id: UUID | None = None
) -> UUID:
    if not action.strip():
        raise ValueError("Audit action is required")
    if not conn.in_transaction():
        raise ValueError("Audit append requires the transaction containing the audited operation")
    # This PostgreSQL lock serializes independent writers even when the ledger is empty.
    conn.execute(text("LOCK TABLE audit_events IN SHARE ROW EXCLUSIVE MODE"))
    last = conn.execute(
        text("SELECT chain_index, event_hash FROM audit_events ORDER BY chain_index DESC LIMIT 1")
    ).one_or_none()
    if last is not None and last.chain_index is None:
        raise RuntimeError("Legacy audit entries require migration verification before appending")
    index = 1 if last is None else int(last.chain_index) + 1
    previous = None if last is None else str(last.event_hash)
    event_id = uuid4()
    at = datetime.now(UTC)
    serialized = json.dumps(payload, allow_nan=False)
    normalized = conn.execute(
        text("SELECT CAST(:payload AS jsonb)"), {"payload": serialized}
    ).scalar_one()
    digest = _event_hash(index, previous, event_id, actor_id, action, at, normalized)
    conn.execute(
        text("""
            INSERT INTO audit_events
                (id, actor_id, action, occurred_at, payload, previous_hash, event_hash, chain_index)
            VALUES (:id, :actor, :action, :at, CAST(:payload AS jsonb), :previous, :hash, :index)
        """),
        {
            "id": event_id,
            "actor": actor_id,
            "action": action,
            "at": at,
            "payload": serialized,
            "previous": previous,
            "hash": digest,
            "index": index,
        },
    )
    return event_id


def first_invalid_index(conn: Connection) -> int | None:
    previous = None
    rows = conn.execute(
        text("""
        SELECT chain_index, previous_hash, id, actor_id, action, occurred_at, payload, event_hash
        FROM audit_events ORDER BY chain_index NULLS FIRST
    """)
    )
    for index, row in enumerate(rows, start=1):
        if row.chain_index != index or row.previous_hash != previous:
            return index
        expected = _event_hash(
            index, previous, row.id, row.actor_id, row.action, row.occurred_at, row.payload
        )
        if expected != row.event_hash:
            return index
        previous = expected
    return None

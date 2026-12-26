"""Transactional persistence for immutable structure and box history."""

import hashlib
from dataclasses import asdict
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, text

from packages.data.timebase import utc
from packages.strategy_core.structure import StructureEvent, wire


def append_structure(conn: Connection, replay_id: UUID, events: tuple[StructureEvent, ...]) -> None:
    if not events:
        return
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
        {"identity": str(replay_id)},
    )
    last = conn.execute(
        text("""
            SELECT sequence, available_at FROM structure_journal
            WHERE replay_id=:id ORDER BY sequence DESC LIMIT 1
        """),
        {"id": replay_id},
    ).one_or_none()
    tail = last.sequence if last else 0
    previous = last.available_at if last else None
    for event in events:
        body = wire(asdict(event))
        checksum = hashlib.sha256(body).hexdigest()
        params = {
            "id": replay_id,
            "seq": event.sequence,
            "available": event.available_at,
            "box": event.box.version if event.box else None,
            "event": body.decode(),
            "sha": checksum,
        }
        if event.sequence <= tail:
            existing = conn.scalar(
                text(
                    "SELECT event_sha256 FROM structure_journal "
                    "WHERE replay_id=:id AND sequence=:seq"
                ),
                params,
            )
            if existing != checksum:
                raise ValueError("Existing structure journal event differs")
            continue
        if event.sequence != tail + 1 or (previous and event.available_at < previous):
            raise ValueError("Structure event would introduce a gap or rewrite time")
        conn.execute(
            text("""
                INSERT INTO structure_journal VALUES
                    (:id,:seq,:available,:box,CAST(:event AS jsonb),:sha)
            """),
            params,
        )
        tail, previous = event.sequence, event.available_at


def box_as_of(
    conn: Connection, replay_id: UUID, box_version: int, through: datetime
) -> dict[str, object] | None:
    row = conn.scalar(
        text("""
            SELECT event->'box' FROM structure_journal
            WHERE replay_id=:id AND box_version=:box AND available_at<=:through
              AND event->>'kind' IN (
                  'BOX_CREATED','LIFT','BOX_SUPERSEDED','BOX_CONFIRMED','BOX_INVALIDATED','BOX_EXPIRED'
              )
            ORDER BY sequence DESC LIMIT 1
        """),
        {"id": replay_id, "box": box_version, "through": utc(through)},
    )
    if not isinstance(row, dict):
        return None
    return row

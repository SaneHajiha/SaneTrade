"""Lease, retry and atomically acknowledge database-local delivery effects."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text


@dataclass(frozen=True)
class Message:
    id: UUID
    topic: str
    payload: dict[str, Any]
    token: UUID


def enqueue(
    conn: Connection, key: UUID, topic: str, payload: Mapping[str, Any], max_attempts: int = 5
) -> None:
    values = {
        "id": key,
        "topic": topic,
        "payload": json.dumps(dict(payload)),
        "max_attempts": max_attempts,
    }
    conn.execute(
        text("""
        INSERT INTO outbox (id, topic, payload, max_attempts)
        VALUES (:id, :topic, CAST(:payload AS jsonb), :max_attempts)
        ON CONFLICT (id) DO NOTHING
    """),
        values,
    )
    existing = conn.execute(
        text("""
        SELECT topic = :topic AND payload = CAST(:payload AS jsonb)
               AND max_attempts = :max_attempts FROM outbox WHERE id = :id
    """),
        values,
    ).scalar_one()
    if not existing:
        raise ValueError("Idempotency key already refers to a different message")


def claim(engine: Engine, lease_seconds: int = 30) -> Message | None:
    if lease_seconds < 1:
        raise ValueError("A positive lease is required")
    with engine.begin() as conn:
        conn.execute(
            text("""
            WITH expired AS (
                SELECT id FROM outbox WHERE delivered_at IS NULL AND dead_at IS NULL
                AND available_at <= clock_timestamp() AND attempts >= max_attempts
                FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox SET dead_at = clock_timestamp(), lease_token = NULL
            FROM expired WHERE outbox.id = expired.id
        """)
        )
        token = uuid4()
        row = conn.execute(
            text("""
            WITH candidate AS (
                SELECT id FROM outbox WHERE delivered_at IS NULL AND dead_at IS NULL
                AND available_at <= clock_timestamp() AND attempts < max_attempts
                ORDER BY available_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox SET attempts = attempts + 1, lease_token = :token,
                available_at = clock_timestamp() + (:seconds * interval '1 second')
            FROM candidate WHERE outbox.id = candidate.id
            RETURNING outbox.id, topic, payload
        """),
            {"token": token, "seconds": lease_seconds},
        ).one_or_none()
        return None if row is None else Message(row.id, row.topic, row.payload, token)


def deliver(engine: Engine, msg: Message, handler: Callable[[Connection, Message], None]) -> bool:
    with engine.begin() as conn:
        owned = conn.execute(
            text("""
            SELECT id FROM outbox
            WHERE id = :id AND lease_token = :token AND available_at > clock_timestamp()
            AND delivered_at IS NULL AND dead_at IS NULL FOR UPDATE
        """),
            {"id": msg.id, "token": msg.token},
        ).scalar_one_or_none()
        if owned is None:
            return False
        conn.execute(text("INSERT INTO outbox_receipts (message_id) VALUES (:id)"), {"id": msg.id})
        handler(conn, msg)
        conn.execute(
            text("""
            UPDATE outbox SET delivered_at = clock_timestamp(), lease_token = NULL WHERE id = :id
        """),
            {"id": msg.id},
        )
        return True


def run_next(
    engine: Engine, handler: Callable[[Connection, Message], None], retry_seconds: int = 1
) -> bool:
    if retry_seconds < 0:
        raise ValueError("Retry delay must be nonnegative")
    msg = claim(engine)
    if msg is None:
        return False
    try:
        deliver(engine, msg, handler)
    except Exception:
        with engine.begin() as conn:
            conn.execute(
                text("""
                UPDATE outbox SET available_at = clock_timestamp() +
                    (:seconds * interval '1 second'), lease_token = NULL,
                    dead_at = CASE WHEN attempts >= max_attempts THEN clock_timestamp() END
                WHERE id = :id AND lease_token = :token AND delivered_at IS NULL
            """),
                {"seconds": retry_seconds, "id": msg.id, "token": msg.token},
            )
        raise
    return True

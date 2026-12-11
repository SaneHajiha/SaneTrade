"""Short-lived worker leases for restartable research jobs."""

import json
import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Connection, text


@dataclass(frozen=True)
class ResearchLease:
    job_id: UUID
    lease_id: UUID
    input_sha256: str
    seed: int
    position: int
    checkpoint: dict[str, object]


def _json(value: dict[str, object]) -> str:
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def submit(conn: Connection, job_id: UUID, input_sha256: str, seed: int) -> None:
    if not re.fullmatch(r"[a-f0-9]{64}", input_sha256) or not 0 <= seed < 2**63:
        raise ValueError("Expected a SHA-256 input identity and a nonnegative 63-bit seed")
    params = {"id": job_id, "input": input_sha256, "seed": seed}
    conn.execute(
        text("""
            INSERT INTO research_jobs (id, input_sha256, seed)
            VALUES (:id, :input, :seed) ON CONFLICT (id) DO NOTHING
        """),
        params,
    )
    same = conn.execute(
        text("SELECT input_sha256=:input AND seed=:seed FROM research_jobs WHERE id=:id"), params
    ).scalar_one()
    if not same:
        raise ValueError("Job identity already represents a different trial")


def claim(
    conn: Connection, lease_seconds: int, *, job_id: UUID | None = None
) -> ResearchLease | None:
    if lease_seconds < 1:
        raise ValueError("A positive lease is required")
    lease_id = uuid4()
    row = conn.execute(
        text("""
            WITH candidate AS (
                SELECT id FROM research_jobs
                WHERE (CAST(:job_id AS uuid) IS NULL OR id=:job_id)
                AND (status='queued' OR (status='running' AND lease_until <= clock_timestamp()))
                ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE research_jobs job SET status='running', lease=:lease,
                lease_until=clock_timestamp() + (:seconds * interval '1 second')
            FROM candidate WHERE job.id=candidate.id
            RETURNING job.id, job.input_sha256, job.seed, job.position, job.checkpoint
        """),
        {"lease": lease_id, "seconds": lease_seconds, "job_id": job_id},
    ).one_or_none()
    return (
        None
        if row is None
        else ResearchLease(
            row.id, lease_id, row.input_sha256, row.seed, row.position, row.checkpoint
        )
    )


def checkpoint(
    conn: Connection,
    lease: ResearchLease,
    position: int,
    payload: dict[str, object],
    *,
    lease_seconds: int,
) -> bool:
    if position < 0 or lease_seconds < 1:
        raise ValueError("Expected a nonnegative checkpoint and positive lease")
    row = conn.execute(
        text("""
            UPDATE research_jobs SET position=:position, checkpoint=CAST(:data AS jsonb),
                lease_until=clock_timestamp() + (:seconds * interval '1 second')
            WHERE id=:id AND lease=:lease AND lease_until > clock_timestamp()
            AND (position < :position OR (position=:position AND checkpoint=CAST(:data AS jsonb)))
            RETURNING id
        """),
        {
            "id": lease.job_id,
            "lease": lease.lease_id,
            "position": position,
            "data": _json(payload),
            "seconds": lease_seconds,
        },
    ).scalar_one_or_none()
    return row is not None


def finish(
    conn: Connection,
    lease: ResearchLease,
    result: dict[str, object],
    outcome: Literal["done", "failed"],
) -> bool:
    row = conn.execute(
        text("""
            UPDATE research_jobs SET status=:outcome, result=CAST(:result AS jsonb),
                lease=NULL, lease_until=NULL
            WHERE id=:id AND lease=:lease AND lease_until > clock_timestamp()
            RETURNING id
        """),
        {"id": lease.job_id, "lease": lease.lease_id, "result": _json(result), "outcome": outcome},
    ).scalar_one_or_none()
    return row is not None


def cancel(conn: Connection, job_id: UUID) -> bool:
    row = conn.execute(
        text("""
            UPDATE research_jobs SET status='cancelled', lease=NULL, lease_until=NULL
            WHERE id=:id AND status IN ('queued','running') RETURNING id
        """),
        {"id": job_id},
    ).scalar_one_or_none()
    return row is not None


def resume(conn: Connection, job_id: UUID) -> bool:
    row = conn.execute(
        text("""
            UPDATE research_jobs SET status='queued', result=NULL
            WHERE id=:id AND status IN ('cancelled','failed') RETURNING id
        """),
        {"id": job_id},
    ).scalar_one_or_none()
    return row is not None

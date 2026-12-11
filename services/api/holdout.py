"""Server-only, owner-authorized single-use research holdout claims."""

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, text

from services.api.audit import append_event


@dataclass(frozen=True)
class HoldoutClaim:
    object_ref: UUID
    expected_sha256: str


def _owner(conn: Connection, actor: UUID) -> None:
    allowed = conn.scalar(
        text("""
            SELECT EXISTS(
                SELECT 1 FROM user_roles r JOIN users u ON u.id=r.user_id
                WHERE r.user_id=:actor AND r.role='owner' AND u.enabled
            )
        """),
        {"actor": actor},
    )
    if not allowed:
        raise PermissionError("Verified research owner required")


def seal(
    conn: Connection,
    *,
    actor: UUID,
    holdout: UUID,
    hypothesis: UUID,
    object_ref: UUID,
    expected_sha256: str,
) -> None:
    _owner(conn, actor)
    if not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
        raise ValueError("Invalid holdout checksum")
    conn.execute(
        text(
            "INSERT INTO research_holdouts(id,hypothesis,object_ref,digest) "
            "VALUES(:id,:hyp,:ref,:digest)"
        ),
        {"id": holdout, "hyp": hypothesis, "ref": object_ref, "digest": expected_sha256},
    )
    append_event(conn, "holdout.sealed", {"holdout_id": str(holdout)}, actor_id=actor)


def claim(conn: Connection, *, actor: UUID, holdout: UUID) -> HoldoutClaim:
    _owner(conn, actor)
    claimed = conn.execute(
        text("""
            INSERT INTO research_holdout_claims(holdout,researcher)
            SELECT id,:actor FROM research_holdouts WHERE id=:id
            ON CONFLICT(holdout) DO NOTHING RETURNING holdout
        """),
        {"id": holdout, "actor": actor},
    ).scalar_one_or_none()
    if claimed is None:
        raise PermissionError("Unknown or previously accessed holdout")
    row = conn.execute(
        text("SELECT object_ref,digest FROM research_holdouts WHERE id=:id"),
        {"id": holdout},
    ).one()
    append_event(conn, "holdout.claimed", {"holdout_id": str(holdout)}, actor_id=actor)
    return HoldoutClaim(row.object_ref, row.digest)

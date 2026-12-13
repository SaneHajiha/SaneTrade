"""Persist safe synthetic council trials. The request has no provider or data capability."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, text

from packages.ai.gateway import Advisory, AdvisoryRole, Completion, Evidence, Policy, Request
from packages.ai.roles import ROLES, Panel, route
from services.api.audit import append_event

MODEL = "sanetrade-advisory-fixture-v1"
DIGEST = hashlib.sha256(MODEL.encode()).hexdigest()


class CouncilRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    panel: Panel


class AdvisoryRecord(BaseModel):
    role: AdvisoryRole
    status: str
    prompt_digest: str
    advisory: Advisory | None
    prompt_version: str | None = None
    cost: Decimal | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class CouncilResult(BaseModel):
    id: UUID
    panel: Panel
    model_digest: str
    created_at: datetime
    source: Literal["SYNTHETIC"] = "SYNTHETIC"
    rounds: int
    agreement: Literal["agreement", "disagreement", "insufficient"]
    records: list[AdvisoryRecord]


def _mock(request: Request) -> Completion:
    stance: Literal["bull", "bear", "neutral", "abstain"] = "neutral"
    if request.role == "bull":
        stance = "bull"
    elif request.role == "bear":
        stance = "bear"
    statement = Advisory(
        stance=stance,
        statement_fa="ارزیابی آزمایشی شواهد مصنوعی برای نقش " + request.role,
        evidence_ids=tuple(item.key for item in request.evidence),
    )
    return Completion(statement.model_dump_json(), DIGEST, Decimal(0))


def run_council(conn: Connection, panel: Panel, *, owner: str | None = None) -> CouncilResult:
    at = datetime(2026, 3, 16, tzinfo=UTC)
    evidence = tuple(
        Evidence(f"demo-{topic}", at - timedelta(minutes=5), "شاهد مصنوعی", "SYNTHETIC", topic)
        for topic in dict.fromkeys(topic for role in ROLES for topic in role.topics)
    )
    routed = route(
        _mock,
        Policy(MODEL, DIGEST, Decimal(0), Decimal(0), 256, 2),
        evidence,
        panel=panel,
        through=at,
        news_near=True,
        volatility_high=True,
        max_latency_seconds=5,
    )
    key = uuid4()
    report = {
        "rounds": routed.rounds,
        "agreement": routed.agreement,
        "records": [
            AdvisoryRecord(
                role=record.role,
                status=record.status,
                prompt_digest=record.prompt_digest,
                advisory=record.advisory,
                prompt_version=record.prompt_version,
                cost=record.cost,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
            ).model_dump(mode="json")
            for record in routed.runs
        ],
    }
    created = conn.execute(
        text(
            """
            INSERT INTO workspace_ai_runs (id,panel,model_digest,report)
            VALUES (:id,:panel,:digest,CAST(:report AS jsonb)) RETURNING created_at
        """
            if owner is None
            else """
            INSERT INTO workspace_member_ai_runs (id,panel,model_digest,report,owner_login)
            VALUES (:id,:panel,:digest,CAST(:report AS jsonb),:owner) RETURNING created_at
        """
        ),
        {"id": key, "panel": panel, "digest": DIGEST, "report": json.dumps(report), "owner": owner},
    ).scalar_one()
    append_event(
        conn, "workspace.ai.synthetic_run", {"id": str(key), "panel": panel, "actor": owner}
    )
    return CouncilResult.model_validate(
        {"id": key, "panel": panel, "model_digest": DIGEST, "created_at": created, **report}
    )


def council_history(conn: Connection, *, owner: str | None = None) -> list[CouncilResult]:
    return [
        CouncilResult(
            id=row.id,
            panel=row.panel,
            model_digest=row.model_digest,
            created_at=row.created_at,
            **row.report,
        )
        for row in conn.execute(
            text("""
            SELECT id,panel,model_digest,created_at,report FROM workspace_scoped_ai_runs
            WHERE owner_login IS NOT DISTINCT FROM :owner
            ORDER BY created_at DESC,id LIMIT 25
        """),
            {"owner": owner},
        )
    ]

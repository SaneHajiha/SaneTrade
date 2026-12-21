"""Preregister immutable hypotheses and account for manual and optimizer trials."""

import hashlib
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text


class Hypothesis(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    provenance: Literal["SYNTHETIC", "PREREGISTERED"]
    statement: str = Field(min_length=8, max_length=4000)
    objective: str = Field(min_length=1, max_length=240)
    dataset_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    evaluation_policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Trial(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    fold: str = Field(min_length=1, max_length=48)
    stage: Literal["train", "validation", "oos"]
    seed: int = Field(ge=0, lt=2**63)
    code_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    parameter_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def _wire(model: BaseModel) -> tuple[str, str]:
    body = json.dumps(model.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return body, hashlib.sha256(body.encode()).hexdigest()


def preregister(conn: Connection, key: UUID, actor: UUID, hypothesis: Hypothesis) -> str:
    body, digest = _wire(hypothesis)
    values = {"key": key, "actor": actor, "body": body, "digest": digest}
    conn.execute(
        text("""
            INSERT INTO research_hypotheses(id,researcher,body,digest)
            VALUES(:key,:actor,CAST(:body AS jsonb),:digest) ON CONFLICT(id) DO NOTHING
        """),
        values,
    )
    saved = conn.scalar(
        text("SELECT digest=:digest AND researcher=:actor FROM research_hypotheses WHERE id=:key"),
        values,
    )
    if not saved:
        raise ValueError("Preregistered hypothesis is immutable")
    return digest


def record_trial(
    conn: Connection,
    key: UUID,
    actor: UUID,
    hypothesis: UUID,
    mode: Literal["optimizer", "manual"],
    trial: Trial,
) -> UUID:
    if not conn.scalar(
        text("SELECT EXISTS(SELECT 1 FROM research_hypotheses WHERE id=:id AND researcher=:actor)"),
        {"id": hypothesis, "actor": actor},
    ):
        raise ValueError("Research requires a preregistered hypothesis")
    body, identity = _wire(trial)
    values = {
        "key": key,
        "actor": actor,
        "hyp": hypothesis,
        "body": body,
        "identity": identity,
        "mode": mode,
    }
    conn.execute(
        text("""
            INSERT INTO research_trials(id,hypothesis,researcher,identity,mode,details)
            VALUES(:key,:hyp,:actor,:identity,:mode,CAST(:body AS jsonb))
            ON CONFLICT(hypothesis, identity) DO NOTHING
        """),
        values,
    )
    trial_id = conn.scalar(
        text("SELECT id FROM research_trials WHERE hypothesis=:hyp AND identity=:identity"), values
    )
    if not isinstance(trial_id, UUID):
        raise RuntimeError("The registered trial identity was lost")
    return trial_id

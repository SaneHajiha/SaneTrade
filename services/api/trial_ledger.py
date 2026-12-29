"""Preregister immutable hypotheses and account for manual and optimizer trials."""

import hashlib
import json
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, text

type EvidenceDigest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class EvidenceWindow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    sources: frozenset[EvidenceDigest] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.starts_at >= self.ends_at:
            raise ValueError("Evidence window requires a positive duration")
        return self


class AutopsyPreregistration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    origin: EvidenceWindow
    registered_at: AwareDatetime
    evaluation_from: AwareDatetime
    evaluation_scope: Literal["FORWARD_NON_HOLDOUT"]

    @model_validator(mode="after")
    def prospective(self) -> Self:
        if not self.origin.ends_at <= self.registered_at < self.evaluation_from:
            raise ValueError("Autopsy preregistration must follow origin and precede forward data")
        return self

    def admit(self, evaluation: EvidenceWindow | None) -> None:
        if (
            evaluation is None
            or evaluation.starts_at < self.evaluation_from
            or not self.origin.sources.isdisjoint(evaluation.sources)
        ):
            raise ValueError("Autopsy trials require fresh forward evidence")


class Hypothesis(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    provenance: Literal["SYNTHETIC", "PREREGISTERED"]
    statement: str = Field(min_length=8, max_length=4000)
    objective: str = Field(min_length=1, max_length=240)
    dataset_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    evaluation_policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    autopsy: AutopsyPreregistration | None = None


class Trial(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    fold: str = Field(min_length=1, max_length=48)
    stage: Literal["train", "validation", "oos"]
    seed: int = Field(ge=0, lt=2**63)
    code_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    parameter_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    forward_evidence: EvidenceWindow | None = None


def _wire(model: BaseModel) -> tuple[str, str]:
    value = model.model_dump(mode="json", exclude_none=True)
    # Pydantic serializes sets to arrays. Sort immutable evidence IDs for stable identity.
    if isinstance(model, Hypothesis) and model.autopsy is not None:
        value["autopsy"]["origin"]["sources"] = sorted(model.autopsy.origin.sources)
    if isinstance(model, Trial) and model.forward_evidence is not None:
        value["forward_evidence"]["sources"] = sorted(model.forward_evidence.sources)
    body = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return body, hashlib.sha256(body.encode()).hexdigest()


def preregister(conn: Connection, key: UUID, actor: UUID, hypothesis: Hypothesis) -> str:
    body, digest = _wire(hypothesis)
    live_plan = hypothesis.autopsy if hypothesis.provenance == "PREREGISTERED" else None
    values = {
        "key": key,
        "actor": actor,
        "body": body,
        "digest": digest,
        "from": live_plan.evaluation_from if live_plan else None,
        "origin_through": live_plan.origin.ends_at if live_plan else None,
    }
    conn.execute(
        text("""
            INSERT INTO research_hypotheses(id,researcher,body,digest)
            SELECT :key,:actor,CAST(:body AS jsonb),:digest
            WHERE CAST(:from AS timestamptz) IS NULL
                OR (CAST(:origin_through AS timestamptz)<=now()
                    AND now()<CAST(:from AS timestamptz))
            ON CONFLICT(id) DO NOTHING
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
    saved = conn.execute(
        text(
            "SELECT body, registered_at, now() AS clock FROM research_hypotheses "
            "WHERE id=:id AND researcher=:actor"
        ),
        {"id": hypothesis, "actor": actor},
    ).one_or_none()
    if saved is None:
        raise ValueError("Research requires a preregistered hypothesis")
    registered = Hypothesis.model_validate(saved.body)
    if registered.autopsy is not None:
        if trial.stage != "oos":
            raise ValueError("Autopsy trials must use their predeclared forward partition")
        registered.autopsy.admit(trial.forward_evidence)
        if registered.provenance == "PREREGISTERED":
            evidence = trial.forward_evidence
            if (
                evidence is None
                or not saved.registered_at < evidence.starts_at < evidence.ends_at <= saved.clock
            ):
                raise ValueError(
                    "Forward evidence must be complete and after server preregistration"
                )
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

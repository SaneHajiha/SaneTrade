"""Synthetic advisory-role orchestration with a shared cap and no authority effects."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.ai.gateway import AdvisoryRole, Evidence, Policy, Prompt, Provider, Record, advise

ROLES: tuple[AdvisoryRole, ...] = ("evidence", "bull", "bear", "judge", "summary")


@dataclass(frozen=True)
class Council:
    status: Literal["complete", "degraded"]
    categorical_agreement: Literal["agreement", "disagreement", "insufficient"]
    records: tuple[Record, ...]
    cost: Decimal


def review(
    *,
    provider: Provider,
    policy: Policy,
    prompts: dict[AdvisoryRole, Prompt],
    evidence: tuple[Evidence, ...],
    through: datetime,
) -> Council:
    if set(prompts) != set(ROLES):
        raise ValueError("Council needs one pinned prompt for each registered role")
    used = Decimal(0)
    records = []
    for role in ROLES:
        result = advise(
            provider=provider,
            policy=policy,
            prompt=prompts[role],
            evidence=evidence,
            through=through,
            role=role,
            used_cost=used,
        )
        used += result.cost
        records.append(result)
        if result.status == "BUDGET":
            break
    agreement: Literal["agreement", "disagreement", "insufficient"] = "insufficient"
    if len(records) >= 3:
        bull, bear = records[1].advisory, records[2].advisory
        if bull and bear and bull.stance != "abstain" and bear.stance != "abstain":
            agreement = "agreement" if bull.stance == bear.stance else "disagreement"
    status: Literal["complete", "degraded"] = (
        "complete"
        if all(result.status == "VALID" for result in records) and len(records) == len(ROLES)
        else "degraded"
    )
    return Council(status, agreement, tuple(records), used)

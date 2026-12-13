"""Typed research predicates over one closed-bar observation."""

from operator import eq, ge, gt, le, lt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

type Metric = Literal["close_ticks", "atr_ticks", "box_height_ticks", "spread_ticks"]
type StructuralFlag = Literal["bos", "choch", "mitigation"]
type Truth = Literal["MATCH", "NO_MATCH", "MISSING"]
type TickCount = Annotated[int, Field(strict=True, ge=0, le=10**12)]
COMPARISONS = {"eq": eq, "ge": ge, "gt": gt, "le": le, "lt": lt}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NumericCondition(StrictModel):
    kind: Literal["numeric"]
    metric: Metric
    op: Literal["eq", "ge", "gt", "le", "lt"]
    ticks: TickCount


class StructureCondition(StrictModel):
    kind: Literal["structure"]
    flag: StructuralFlag
    expected: bool = Field(strict=True)


type Condition = Annotated[NumericCondition | StructureCondition, Field(discriminator="kind")]


class RuleGroup(StrictModel):
    combine: Literal["all", "any"]
    conditions: list[Condition] = Field(min_length=1, max_length=12)


class ResearchRules(StrictModel):
    schema_version: Literal[1]
    entry: RuleGroup
    exit: RuleGroup


class ClosedObservation(StrictModel):
    provenance: Literal["SYNTHETIC", "UNVERIFIED_DST"]
    metrics: dict[Metric, TickCount | None]
    structure: dict[StructuralFlag, bool | None]


class RuleCheck(BaseModel):
    outcome: Truth
    missing: list[str]


class RuleEvaluation(BaseModel):
    provenance: Literal["SYNTHETIC", "UNVERIFIED_DST"]
    entry: RuleCheck
    exit: RuleCheck


def evaluate_group(group: RuleGroup, observation: ClosedObservation) -> RuleCheck:
    observed: list[bool] = []
    missing: set[str] = set()
    for condition in group.conditions:
        if isinstance(condition, NumericCondition):
            value = observation.metrics.get(condition.metric)
            if value is None:
                missing.add(condition.metric)
            else:
                observed.append(COMPARISONS[condition.op](value, condition.ticks))
        else:
            flag = observation.structure.get(condition.flag)
            if flag is None:
                missing.add(condition.flag)
            else:
                observed.append(flag is condition.expected)
    outcome: Truth
    if group.combine == "all" and False in observed:
        outcome = "NO_MATCH"
    elif group.combine == "any" and True in observed:
        outcome = "MATCH"
    elif missing:
        outcome = "MISSING"
    else:
        outcome = "MATCH" if group.combine == "all" else "NO_MATCH"
    return RuleCheck(outcome=outcome, missing=sorted(missing))


def evaluate_rules(rules: ResearchRules, observation: ClosedObservation) -> RuleEvaluation:
    return RuleEvaluation(
        provenance=observation.provenance,
        entry=evaluate_group(rules.entry, observation),
        exit=evaluate_group(rules.exit, observation),
    )

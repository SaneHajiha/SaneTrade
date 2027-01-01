"""Typed research predicates over bounded, time-ordered closed bars."""

from datetime import datetime
from decimal import Decimal
from operator import eq, ge, gt, le, lt
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

type Metric = Literal["close_ticks", "atr_ticks", "box_height_ticks", "spread_ticks"]
type StructuralFlag = Literal["bos", "choch", "mitigation"]
type Truth = Literal["MATCH", "NO_MATCH", "MISSING"]
type TickCount = Annotated[int, Field(strict=True, ge=0, le=10**12)]
COMPARISONS = {"eq": eq, "ge": ge, "gt": gt, "le": le, "lt": lt}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NumericCondition(StrictModel):
    lag: int = Field(default=0, strict=True, ge=0, le=64)
    kind: Literal["numeric"]
    metric: Metric
    op: Literal["eq", "ge", "gt", "le", "lt"]
    ticks: TickCount


class StructureCondition(StrictModel):
    lag: int = Field(default=0, strict=True, ge=0, le=64)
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

    def metric_value(self, metric: Metric) -> int | Decimal | None:
        return self.metrics.get(metric)


class RuleCheck(BaseModel):
    outcome: Truth
    missing: list[str]


class RuleEvaluation(BaseModel):
    provenance: Literal["SYNTHETIC", "UNVERIFIED_DST"]
    entry: RuleCheck
    exit: RuleCheck


def evaluate_group(
    group: RuleGroup, observation: ClosedObservation, previous: tuple[ClosedObservation, ...] = ()
) -> RuleCheck:
    observed: list[bool] = []
    missing: set[str] = set()
    for condition in group.conditions:
        if condition.lag > len(previous):
            missing.add(f"bar[-{condition.lag}]")
            continue
        row = previous[-condition.lag] if condition.lag else observation
        if isinstance(condition, NumericCondition):
            value = row.metric_value(condition.metric)
            if value is None:
                missing.add(condition.metric)
            else:
                observed.append(COMPARISONS[condition.op](value, condition.ticks))
        else:
            flag = row.structure.get(condition.flag)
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


class ClosedBar(ClosedObservation):
    closed_at: AwareDatetime
    available_at: AwareDatetime


class RuleTape(StrictModel):
    through: AwareDatetime
    bars: list[ClosedBar] = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def causal(self) -> "RuleTape":
        prior: ClosedBar | None = None
        for row in self.bars:
            if row.closed_at > row.available_at or row.provenance != self.bars[0].provenance:
                raise ValueError("Invalid availability or mixed provenance")
            if prior and (
                row.closed_at <= prior.closed_at or row.available_at < prior.available_at
            ):
                raise ValueError(
                    "Expected strictly ordered unique bars with monotonic availability"
                )
            prior = row
        return self


class RuleStep(BaseModel):
    available_at: datetime
    event: Literal["ENTER", "EXIT", "WAIT", "HOLD", "MISSING"]
    active: bool
    missing: list[str]


class RuleTapeResult(BaseModel):
    provenance: Literal["SYNTHETIC", "UNVERIFIED_DST"]
    steps: list[RuleStep]
    research_only: Literal[True] = True


def replay_rules(rules: ResearchRules, tape: RuleTape) -> RuleTapeResult:
    steps = []
    active = False
    for i, bar in enumerate(tape.bars):
        if bar.available_at > tape.through:
            break
        check = evaluate_group(
            rules.exit if active else rules.entry, bar, tuple(tape.bars[max(0, i - 64) : i])
        )
        event: Literal["ENTER", "EXIT", "WAIT", "HOLD", "MISSING"]
        if check.outcome == "MISSING":
            event = "MISSING"
        elif check.outcome == "MATCH":
            event = "EXIT" if active else "ENTER"
            active = not active
        else:
            event = "HOLD" if active else "WAIT"
        steps.append(
            RuleStep(
                available_at=bar.available_at, event=event, active=active, missing=check.missing
            )
        )
    return RuleTapeResult(provenance=tape.bars[0].provenance, steps=steps)

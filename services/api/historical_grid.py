"""Bounded in-sample Optuna diagnostics. No account data or market rows go to the sampler."""

import hashlib
import json
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from services.api import optuna_pilot
from services.api.historical_study import HistoricalReport, HistoricalStudy


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    smoothing: Literal["sma_tr", "wilder"]
    gap_policy: Literal["ignore", "require_body_cross"]


class GridObservation(BaseModel):
    variant: Literal["FIXED", "ATR_A", "ATR_B"]
    settled: int = Field(ge=0)
    net: Decimal | None
    drawdown: Decimal | None
    cost: Decimal | None
    open_trades: int = Field(ge=0)


class GridRow(Choice):
    source: str
    replay: str
    reason: str
    observations: list[GridObservation]


class GridPlan(BaseModel):
    choices: list[Choice] = Field(min_length=4, max_length=4)
    fronts: dict[str, list[int]]


def plan(seed: int, rows: list[GridRow]) -> GridPlan:
    # Only the objective pairs and categorical inputs enter the isolated interpreter.
    history = [
        {
            **row.model_dump(include={"smoothing", "gap_policy"}),
            "objectives": {
                b.variant: [str(b.net), str(b.drawdown)]
                if b.settled and not b.open_trades and b.net is not None and b.drawdown is not None
                else None
                for b in row.observations
            },
        }
        for row in rows
    ]
    result = GridPlan.model_validate_json(
        optuna_pilot.pilot_section(
            {"sampler": "optuna_history", "history": history, "seed": seed, "end": 4}
        )
    )
    if len({(c.smoothing, c.gap_policy) for c in result.choices}) != 4 or len(rows) > 4:
        raise ValueError("Invalid history grid")
    for row, choice in zip(rows, result.choices[: len(rows)], strict=True):
        if (row.smoothing, row.gap_policy) != (choice.smoothing, choice.gap_policy):
            raise ValueError("Invalid historical grid prefix")
    if set(result.fronts) != {"FIXED", "ATR_A", "ATR_B"} or any(
        i not in range(len(rows)) for front in result.fronts.values() for i in front
    ):
        raise ValueError("Invalid front")
    return result


def observe(report: HistoricalReport, previous: list[GridRow]) -> GridRow:
    diag = report.diagnostics
    if (
        report.parameters.gap_policy == "count_as_bos"
        or report.execution != "M1_CHECKED_BID_ASK"
        or report.clock != "REVIEWED_UTC"
        or not report.source_hashes
        or report.costs != "HYPOTHETICAL"
        or not diag
        or diag.result in ("INSUFFICIENT_WARMUP", "STRUCTURAL_ONLY")
        or len(report.portfolios) != 3
        or {b.variant for b in report.portfolios} != {"FIXED", "ATR_A", "ATR_B"}
    ):
        raise ValueError("Unqualified historical window")
    source = hashlib.sha256(json.dumps(sorted(report.source_hashes)).encode()).hexdigest()
    if any(row.source != source for row in previous):
        raise ValueError("Market inputs changed")
    return GridRow(
        smoothing=report.parameters.smoothing,
        gap_policy=report.parameters.gap_policy,
        source=source,
        replay=report.source_sha256,
        reason=diag.result,
        observations=[
            GridObservation(
                variant=b.variant,
                settled=b.settled,
                net=b.net_profit,
                drawdown=b.max_liquidation_drawdown,
                cost=b.total_cost,
                open_trades=sum(t.exit_at is None for t in b.trades),
            )
            for b in report.portfolios
        ],
    )


def parameters(study: HistoricalStudy, choice: Choice) -> HistoricalStudy:
    return HistoricalStudy.model_validate({**study.model_dump(), **choice.model_dump()})

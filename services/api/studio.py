"""Private, read-only H4 inspection. No fills, account data or executable signals."""

from decimal import Decimal
from pathlib import Path
from typing import Literal

from packages.strategy_core.research_rules import ResearchRules, StrictModel
from packages.strategy_core.structure import StructureState
from services.api.historical_study import (
    HistoricalStudy,
    _execution_bars,
    _warmup_bars,
    _witness,
    structure_trace,
)
from services.api.history_replay import collect


class Frame(StrictModel):
    confirmed_label: int
    candle: tuple[int, int, int, int]
    trend: str | None
    run_up: int
    run_down: int
    box: tuple[int, int, int, str, str] | None
    atr_ticks: Decimal | None
    events: list[str]
    entry: str
    exit: str
    decision: str
    missing: list[str]
    breakdown: int | None
    warmup: bool


class StructurePreview(StrictModel):
    scope: Literal["STRUCTURE_ONLY"] = "STRUCTURE_ONLY"
    clock: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    gaps: int
    warmup_size: int
    frames: list[Frame]


def preview_structure(
    root: Path, rules: ResearchRules, params: HistoricalStudy
) -> StructurePreview:
    days = (params.end - params.start).days + 1
    bars, *_ = collect(root, "xchief-h4-native", params.start, days)
    if not bars:
        raise FileNotFoundError
    admitted = _witness(root, params.start, params.end)
    execution = _execution_bars(admitted[0], bars) if admitted else bars
    if not execution:
        raise FileNotFoundError
    prior = _warmup_bars(root, admitted[0])[0] if admitted else []
    boundary = execution[0].time
    states: list[tuple[StructureState, Decimal | None]] = []

    def observe(state: StructureState, atr: Decimal | None) -> None:
        states.append((state, atr))

    # Never sample a future quote or infer a spread for a structural preview.
    steps, gaps, _ = structure_trace([*prior, *execution], rules, params, boundary, {}, observe)
    frames: list[Frame] = []
    for row, (state, atr) in zip(steps, states, strict=True):
        box = state.active
        frames.append(
            Frame(
                confirmed_label=row.close_label_s,
                candle=(row.open_ticks, row.high_ticks, row.low_ticks, row.close_ticks),
                trend=state.trend,
                run_up=state.runs.up.count,
                run_down=state.runs.down.count,
                box=(box.lower, box.upper, box.version, box.direction, box.status) if box else None,
                atr_ticks=atr,
                events=row.events,
                entry=row.entry_check.outcome,
                exit=row.exit_check.outcome,
                decision=row.action,
                missing=row.missing,
                breakdown=row.short_bos_ticks,
                warmup=row.close_label_s <= boundary,
            )
        )
    return StructurePreview(frames=frames, gaps=gaps, warmup_size=len(prior))

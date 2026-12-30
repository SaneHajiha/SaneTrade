"""Causal archive diagnostics for the research scanner, without quote or fill inference."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.runs import RunPolicy
from packages.strategy_core.signals import FIXED_STOP_PRICE_V1, FIXED_TARGET_PRICE_V1
from packages.strategy_core.structure import StructurePolicy, StructureState, step_structure
from services.api.history_replay import INCREMENT, price
from services.api.owner_chart import PERIODS, Candle


class ArchiveScanner(BaseModel):
    provenance: Literal["HISTORICAL_REPLAY"] = "HISTORICAL_REPLAY"
    preset: Literal["A_G1_RESEARCH"] = "A_G1_RESEARCH"
    last_closed_label: int | None = None
    status: Literal["INSUFFICIENT_HISTORY", "WAIT_STRUCTURE", "WAIT_BOS", "RESEARCH_CANDIDATE"] = (
        "INSUFFICIENT_HISTORY"
    )
    trend: Literal["UP", "DOWN"] | None = None
    run_up: int = 0
    run_down: int = 0
    run_confirmed: bool = False
    bos_ticks: int | None = None
    box_floor_ticks: int | None = None
    box_ceiling_ticks: int | None = None
    box_midpoint_ticks: Decimal | None = None
    reference_close_ticks: int | None = None
    stop_ticks: int | None = None
    target_ticks: int | None = None
    reward_risk: Decimal | None = None
    expiry_label: int | None = None


def scanner(bars: list[Candle]) -> ArchiveScanner:
    """Scan only adjacent closed H4 observations. The newest bar proves adjacency."""
    if len(bars) < 2:
        return ArchiveScanner()
    period = PERIODS["H4"]
    policy = StructurePolicy(
        RunPolicy("A", 5, Decimal("0.1"), "immediate_prev", True, None, None, False),
        "G1",
        "ignore",
        "wick",
        None,
        None,
        None,
    )
    state = StructureState()
    result = ArchiveScanner()
    for i, (bar, following) in enumerate(zip(bars, bars[1:], strict=False)):
        if following.time - bar.time != period:
            state, result = StructureState(), ArchiveScanner()
            continue
        at = datetime(2000, 1, 1, tzinfo=UTC) + timedelta(seconds=i + 1)
        opening, high, low, close = map(price, (bar.open, bar.high, bar.low, bar.close))
        prior = state
        state, events = step_structure(
            state,
            BarClosed(EventTimes(at, at, at), at - timedelta(seconds=1), opening, high, low, close),
            policy,
            atr_ticks=None,
        )
        box = state.active
        support = prior.active or box
        bos = None
        if (
            support
            and support.direction == "DOWN"
            and any(event.kind == "BOS" and event.direction == "DOWN" for event in events)
        ):
            anchor = (
                prior.active.lower
                if prior.active
                else (prior.pending.geometry.lower if prior.pending is not None else None)
            )
            if anchor is not None and close < anchor:
                bos = anchor
        stop = bos + int(FIXED_STOP_PRICE_V1 / INCREMENT) if bos is not None else None
        target = close - int(FIXED_TARGET_PRICE_V1 / INCREMENT) if stop is not None else None
        candidate = stop is not None and target is not None and 0 < target < close < stop
        result = ArchiveScanner(
            last_closed_label=following.time,
            status="RESEARCH_CANDIDATE" if candidate else "WAIT_BOS" if box else "WAIT_STRUCTURE",
            trend=state.trend,
            run_up=state.runs.up.count,
            run_down=state.runs.down.count,
            run_confirmed=any(event.kind == "RUN_CONFIRMED" for event in events),
            bos_ticks=bos,
            box_floor_ticks=box.lower if box else None,
            box_ceiling_ticks=box.upper if box else None,
            box_midpoint_ticks=box.midpoint if box else None,
            reference_close_ticks=close,
            stop_ticks=stop if candidate else None,
            target_ticks=target if candidate else None,
            reward_risk=(
                Decimal(close - target) / (stop - close)
                if stop is not None and target is not None and 0 < target < close < stop
                else None
            ),
        )
    return result

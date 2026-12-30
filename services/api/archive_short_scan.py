"""Causal short-candidate screening on xChief's unverified native H4 archive."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from packages.data.timebase import EventTimes
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.events import BarClosed
from packages.strategy_core.owner_research_signals import ClosedCandle, ObservedBreak, fixed_short
from packages.strategy_core.research_rules import StrictModel
from packages.strategy_core.runs import RunPolicy
from packages.strategy_core.signals import FIXED_STOP_PRICE_V1
from packages.strategy_core.structure import StructurePolicy, StructureState, step_structure
from services.api.history_replay import INCREMENT, price
from services.api.owner_chart import PERIODS, Candle, chart

H4 = PERIODS["H4"]


class ArchiveShortRequest(StrictModel):
    start: date
    end: date
    research_preset: Literal["A_G1_RESEARCH"]
    run_count: int = Field(strict=True, ge=2, le=15)

    @model_validator(mode="after")
    def bounded(self) -> "ArchiveShortRequest":
        if not 0 <= (self.end - self.start).days < 32:
            raise ValueError("Choose an inclusive window of at most 32 labels")
        return self


class ArchiveShortCandidate(StrictModel):
    close_label_s: int
    close_ticks: int
    bos_ticks: int
    fixed_stop_ticks: int
    box_lower_ticks: int
    box_upper_ticks: int
    fill_ticks: None = None
    net_cash: None = None


class ArchiveShortReport(StrictModel):
    request: ArchiveShortRequest
    classification: Literal["RESEARCH_UNVERIFIED"] = "RESEARCH_UNVERIFIED"
    time_basis: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    symbol: Literal["XAUUSD.p"] = "XAUUSD.p"
    broker: Literal["xChief"] = "xChief"
    snapshot_days: list[date]
    snapshot_sha256: list[str]
    eligible_bars: int
    gap_resets: int
    candidates: list[ArchiveShortCandidate]
    fills_unavailable_reason: Literal["NO_CAUSAL_EXECUTABLE_BID_ASK_OR_VERIFIED_CLOCK"] = (
        "NO_CAUSAL_EXECUTABLE_BID_ASK_OR_VERIFIED_CLOCK"
    )


def archive_short_scan(root: Path, request: ArchiveShortRequest) -> ArchiveShortReport:
    dataset = root / "xchief-h4-native"
    if dataset.is_symlink() or not dataset.resolve().is_relative_to(root.resolve()):
        raise ValueError("Unexpected archive storage")
    by_day: list[date] = []
    hashes: list[str] = []
    bars: list[Candle] = []
    for offset in range((request.end - request.start).days + 1):
        day = request.start + timedelta(days=offset)
        try:
            snapshot = chart(dataset, "H4", day, "xchief-h4-native")
        except FileNotFoundError:
            continue
        by_day.append(day)
        hashes.append(snapshot.source_sha256)
        bars.extend(snapshot.candles)
    if len(bars) < 2:
        raise ValueError("The archive does not cover this interval")

    policy = StructurePolicy(
        RunPolicy(
            "A", request.run_count, Decimal("0.1"), "immediate_prev", True, None, None, False
        ),
        "G1",
        "ignore",
        "wick",
        None,
        None,
        None,
    )
    state = StructureState()
    gaps = eligible = 0
    candidates = []
    for index, (bar, following) in enumerate(zip(bars, bars[1:], strict=False)):
        if following.time - bar.time != H4:
            state = StructureState()
            gaps += 1
            continue
        eligible += 1
        # A monotonic research clock drives the reducer. Wall labels remain raw in output.
        close_at = datetime(2000, 1, 1, tzinfo=UTC) + timedelta(hours=4 * (index + 1))
        opened_at = close_at - timedelta(hours=4)
        times = EventTimes(close_at, close_at, close_at)
        opening, high, low, close = map(price, (bar.open, bar.high, bar.low, bar.close))
        prior = state
        state, events = step_structure(
            state, BarClosed(times, opened_at, opening, high, low, close), policy, atr_ticks=None
        )
        if not any(event.kind == "BOS" and event.direction == "DOWN" for event in events):
            continue
        active = prior.active or state.active
        level = (
            prior.active.lower
            if prior.active is not None
            else prior.pending.geometry.lower
            if prior.pending is not None
            else None
        )
        if active is None or level is None:
            continue
        candle = ClosedCandle(
            "H4", opened_at, times, ClosedRange(Decimal(high), Decimal(low), Decimal(close))
        )
        signal = fixed_short(
            f"xchief-h4-label-{following.time}",
            ObservedBreak(candle, Decimal(level)),
            active,
            as_of=close_at,
        )
        if signal is not None:
            candidates.append(
                ArchiveShortCandidate(
                    close_label_s=following.time,
                    close_ticks=close,
                    bos_ticks=level,
                    fixed_stop_ticks=level + int(FIXED_STOP_PRICE_V1 / INCREMENT),
                    box_lower_ticks=active.lower,
                    box_upper_ticks=active.upper,
                )
            )
    return ArchiveShortReport(
        request=request,
        snapshot_days=by_day,
        snapshot_sha256=hashes,
        eligible_bars=eligible,
        gap_resets=gaps,
        candidates=candidates,
    )

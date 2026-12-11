"""Reproducible quote quality assessment without rewriting the source stream."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Reason = Literal["NONPOSITIVE_QUOTE", "CROSSED_QUOTE", "MIDPOINT_JUMP", "TIME_REGRESSION"]


@dataclass(frozen=True)
class QuoteSample:
    source_time_ms: int
    bid_ticks: int
    ask_ticks: int


@dataclass(frozen=True)
class Quarantined:
    index: int
    quote: QuoteSample
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class ObservedGap:
    prior_ms: int
    next_ms: int


@dataclass(frozen=True)
class QualityReport:
    total_rows: int
    quarantine: tuple[Quarantined, ...]
    open_intervals: tuple[ObservedGap, ...]


def assess_quotes(
    quotes: Iterable[QuoteSample], *, max_gap_ms: int, max_midpoint_move_ticks: int
) -> QualityReport:
    """Assess one ordered observation stream using explicit, feed-specific thresholds."""
    if max_gap_ms < 1 or max_midpoint_move_ticks < 1:
        raise ValueError("Quality thresholds must be positive")
    prior_time: int | None = None
    prior_midpoint_twice: int | None = None
    quarantined: list[Quarantined] = []
    gaps: list[ObservedGap] = []
    count = 0
    for index, quote in enumerate(quotes):
        count += 1
        reasons: list[Reason] = []
        if quote.bid_ticks <= 0 or quote.ask_ticks <= 0:
            reasons.append("NONPOSITIVE_QUOTE")
        if quote.ask_ticks < quote.bid_ticks:
            reasons.append("CROSSED_QUOTE")
        if prior_time is not None:
            elapsed = quote.source_time_ms - prior_time
            if elapsed < 0:
                reasons.append("TIME_REGRESSION")
            elif elapsed > max_gap_ms:
                gaps.append(ObservedGap(prior_time, quote.source_time_ms))
                prior_midpoint_twice = None
        midpoint_twice = quote.bid_ticks + quote.ask_ticks
        if (
            not reasons
            and prior_midpoint_twice is not None
            and abs(midpoint_twice - prior_midpoint_twice) > 2 * max_midpoint_move_ticks
        ):
            reasons.append("MIDPOINT_JUMP")
        if reasons:
            quarantined.append(Quarantined(index, quote, tuple(reasons)))
        else:
            prior_midpoint_twice = midpoint_twice
        if prior_time is None or quote.source_time_ms >= prior_time:
            prior_time = quote.source_time_ms
    return QualityReport(count, tuple(quarantined), tuple(gaps))

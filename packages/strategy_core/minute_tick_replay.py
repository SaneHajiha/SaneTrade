"""Resolve M1 exit ambiguity using admitted T0 observations."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.backtest import ExitReason, MinuteQuote, m1_first_touch
from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.signals import ExitPlan

MINUTE = timedelta(minutes=1)
type ResolutionSource = Literal["M1", "T0", "SL_FIRST", "UNRESOLVED"]
type MissingEvidence = Literal["M1_GAP", "M1_NOT_CLOSED", "PARTIAL_ENTRY_MINUTE", "M1_T0_MISMATCH"]


@dataclass(frozen=True)
class TickMinute:
    """A complete quote window admitted by the caller's data quality checks."""

    opened_at: datetime
    available_at: datetime
    quotes: tuple[ObservedQuote, ...]

    def __post_init__(self) -> None:
        opened_at, available_at = utc(self.opened_at), utc(self.available_at)
        if (
            opened_at.second
            or opened_at.microsecond
            or available_at < opened_at + MINUTE
            or not self.quotes
            or any(
                not opened_at <= quote.available_at < opened_at + MINUTE for quote in self.quotes
            )
            or any(
                left.available_at > right.available_at
                for left, right in zip(self.quotes, self.quotes[1:], strict=False)
            )
        ):
            raise ValueError("Invalid complete tick minute")
        object.__setattr__(self, "opened_at", opened_at)
        object.__setattr__(self, "available_at", available_at)


@dataclass(frozen=True)
class HybridExit:
    reason: ExitReason
    source: ResolutionSource
    decided_at: datetime | None
    exit_side_ticks: Decimal | None
    ambiguous_minutes: int
    missing: MissingEvidence | None = None
    execution_quote: ObservedQuote | None = None


def _tick_exit(
    plan: ExitPlan, window: TickMinute, entry: datetime
) -> tuple[Literal["STOP", "TARGET"], Decimal, ObservedQuote] | None:
    long = plan.signal.side == "LONG"
    orientation = 1 if long else -1
    for quote in window.quotes:
        if quote.available_at < entry:
            continue
        price = Decimal(quote.bid_ticks if long else quote.ask_ticks)
        if orientation * (price - plan.stop_ticks) <= 0:
            return "STOP", price, quote
        if orientation * (price - plan.target_ticks) >= 0:
            return "TARGET", price, quote
    return None


def _matches_bid(minute: MinuteQuote, window: TickMinute) -> bool:
    bids = [quote.bid_ticks for quote in window.quotes]
    return (bids[0], min(bids), max(bids)) == (minute.open_bid, minute.low_bid, minute.high_bid)


def resolve_m1_tick(
    plan: ExitPlan,
    bars: tuple[MinuteQuote, ...],
    ticks: tuple[TickMinute, ...],
    *,
    entry_at: datetime,
    as_of: datetime,
) -> HybridExit:
    """Find an exit for an existing fill using only evidence available by the cutoff."""
    entry, cutoff = utc(entry_at), utc(as_of)
    if cutoff < entry:
        raise ValueError("Replay cutoff precedes the fill")
    if any(left.opened_at >= right.opened_at for left, right in zip(bars, bars[1:], strict=False)):
        raise ValueError("M1 windows must be ordered with unique starts")
    by_minute = {window.opened_at: window for window in ticks}
    if len(by_minute) != len(ticks):
        raise ValueError("Duplicate complete tick minute")

    expected = entry.replace(second=0, microsecond=0)
    ambiguous = 0
    evidence_at = entry
    for bar in bars:
        if bar.opened_at < expected:
            continue
        if bar.opened_at != expected:
            if expected + MINUTE > cutoff:
                break
            return HybridExit("AMBIGUOUS", "UNRESOLVED", None, None, ambiguous, "M1_GAP")
        if bar.available_at < expected + MINUTE:
            raise ValueError("M1 quote is available before its close")
        if bar.available_at > cutoff:
            return HybridExit("OPEN", "UNRESOLVED", None, None, ambiguous, "M1_NOT_CLOSED")
        expected += MINUTE
        evidence_at = max(evidence_at, bar.available_at)
        reason = m1_first_touch(
            plan,
            open_bid=bar.open_bid,
            high_bid=bar.high_bid,
            low_bid=bar.low_bid,
            spread_ticks=bar.spread_ticks,
        )
        if reason == "AMBIGUOUS":
            ambiguous += 1
        partial = bar.opened_at < entry
        if partial or reason == "AMBIGUOUS":
            window = by_minute.get(bar.opened_at)
            if window is not None and window.available_at <= cutoff:
                if not _matches_bid(bar, window):
                    return HybridExit(
                        "AMBIGUOUS", "UNRESOLVED", None, None, ambiguous, "M1_T0_MISMATCH"
                    )
                evidence_at = max(evidence_at, window.available_at)
                result = _tick_exit(plan, window, entry)
                if result is not None:
                    return HybridExit(
                        result[0],
                        "T0",
                        evidence_at,
                        result[1],
                        ambiguous,
                        execution_quote=result[2],
                    )
                continue
            if partial:
                return HybridExit(
                    "AMBIGUOUS", "UNRESOLVED", None, None, ambiguous, "PARTIAL_ENTRY_MINUTE"
                )
            return HybridExit("STOP", "SL_FIRST", evidence_at, plan.stop_ticks, ambiguous)
        if reason == "OPEN":
            continue
        opening = bar.open_bid + (bar.spread_ticks if plan.signal.side == "SHORT" else 0)
        at_open = m1_first_touch(
            plan,
            open_bid=bar.open_bid,
            high_bid=bar.open_bid,
            low_bid=bar.open_bid,
            spread_ticks=bar.spread_ticks,
        )
        if at_open != "OPEN":
            price = Decimal(opening)
        else:
            price = plan.stop_ticks if reason == "STOP" else plan.target_ticks
        return HybridExit(reason, "M1", evidence_at, price, ambiguous)
    if expected + MINUTE <= cutoff:
        return HybridExit("AMBIGUOUS", "UNRESOLVED", None, None, ambiguous, "M1_GAP")
    return HybridExit("OPEN", "UNRESOLVED", None, None, ambiguous)

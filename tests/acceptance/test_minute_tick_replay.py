from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.strategy_core.backtest import MinuteQuote
from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.minute_tick_replay import TickMinute, resolve_m1_tick
from packages.strategy_core.signals import ExitPlan, Signal

START = datetime(2026, 3, 5, tzinfo=UTC)
END = START + timedelta(minutes=1)
MID = START + timedelta(seconds=30)
PLAN = ExitPlan(
    Signal("synthetic", START, "LONG", 1, "trend", Decimal(100), Decimal(120)),
    "FIXED",
    Decimal(100),
    Decimal(80),
    Decimal(120),
)
BAR = MinuteQuote(START, END, 100, 121, 79, 1)


def test_falls_back_to_stop_first_and_respects_t0_publication_cutoff() -> None:
    published = END + timedelta(seconds=1)
    window = TickMinute(
        START,
        published,
        (
            ObservedQuote(START, 100, 101),
            ObservedQuote(MID, 121, 122),
            ObservedQuote(MID, 79, 80),
        ),
    )
    early = resolve_m1_tick(PLAN, (BAR,), (window,), entry_at=START, as_of=END)
    assert (early.reason, early.source, early.exit_side_ticks) == ("STOP", "SL_FIRST", 80)
    assert early.execution_quote is None
    late = resolve_m1_tick(PLAN, (BAR,), (window,), entry_at=START, as_of=published)
    assert (late.reason, late.source, late.exit_side_ticks) == ("TARGET", "T0", 121)
    assert late.decided_at == published and late.ambiguous_minutes == 1
    assert late.execution_quote == window.quotes[1]


def test_partial_entry_minute_ignores_pre_entry_ticks() -> None:
    window = TickMinute(
        START,
        END,
        (
            ObservedQuote(START, 100, 101),
            ObservedQuote(START + timedelta(seconds=10), 121, 122),
            ObservedQuote(MID, 79, 80),
        ),
    )
    unresolved = resolve_m1_tick(PLAN, (BAR,), (), entry_at=MID, as_of=END)
    assert unresolved.missing == "PARTIAL_ENTRY_MINUTE"
    result = resolve_m1_tick(PLAN, (BAR,), (window,), entry_at=MID, as_of=END)
    assert (result.source, result.reason, result.exit_side_ticks) == ("T0", "STOP", 79)


def test_missing_minute_or_inconsistent_ticks_cannot_supply_a_fill() -> None:
    second = MinuteQuote(END, END + timedelta(minutes=1), 100, 121, 79, 1)
    gap = resolve_m1_tick(PLAN, (second,), (), entry_at=START, as_of=second.available_at)
    assert gap.missing == "M1_GAP" and gap.exit_side_ticks is None
    bad = TickMinute(START, END, (ObservedQuote(START, 100, 101),))
    mismatch = resolve_m1_tick(PLAN, (BAR,), (bad,), entry_at=START, as_of=END)
    assert mismatch.missing == "M1_T0_MISMATCH" and mismatch.exit_side_ticks is None
    with pytest.raises(ValueError, match="complete tick minute"):
        TickMinute(START, END, (ObservedQuote(END, 100, 101),))


def test_unambiguous_m1_execution_and_no_early_ohlc_access() -> None:
    bar = MinuteQuote(START, END, 100, 121, 99, 1)
    early = resolve_m1_tick(PLAN, (bar,), (), entry_at=START, as_of=MID)
    assert early.missing == "M1_NOT_CLOSED" and early.exit_side_ticks is None
    result = resolve_m1_tick(PLAN, (bar,), (), entry_at=START, as_of=END)
    assert (result.reason, result.source, result.exit_side_ticks) == ("TARGET", "M1", 120)

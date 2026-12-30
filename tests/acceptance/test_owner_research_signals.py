from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.data.timebase import EventTimes
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.backtest import ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.owner_research_signals import (
    ClosedCandle,
    ConfirmedLow,
    ObservedBreak,
    fixed_counter_buy,
    fixed_short,
    last_closed_h4_atr,
)
from packages.strategy_core.signals import plan_exits
from packages.strategy_core.structure import BoxVersion

START = datetime(2026, 3, 5, tzinfo=UTC)
BOX = BoxVersion(1, "DOWN", 340000, 341000, Decimal(340500), None, START, 0)
PIP = Decimal("0.01")


def candle(frame, opened_at, close, delay=1):
    end = opened_at + timedelta(hours=4 if frame == "H4" else 1)
    times = EventTimes(end, end + timedelta(seconds=delay), end + timedelta(seconds=delay))
    return ClosedCandle(frame, opened_at, times, ClosedRange(close + 2, close - 2, close))


def plan(signal, fill, *, tick_size=PIP):
    return plan_exits(
        signal,
        Decimal(fill),
        tick_size=tick_size,
        pip_size=PIP,
        atr_ticks=None,
        atr_reward_multiple=None,
        fixed_policy="OWNER_CANDIDATE",
    )


def test_required_gold_short_levels_and_strict_h4_bos():
    bar = candle("H4", START, Decimal(339990))
    bos = ObservedBreak(bar, Decimal(340000))
    assert fixed_short("synthetic", bos, BOX, as_of=bar.times.event_time) is None
    assert (
        fixed_short(
            "synthetic",
            replace(bos, reference_ticks=bar.prices.close),
            BOX,
            as_of=bar.times.available_at,
        )
        is None
    )
    h1 = candle("H1", START, Decimal(339990))
    assert (
        fixed_short("synthetic", replace(bos, candle=h1), BOX, as_of=h1.times.available_at) is None
    )
    signal = fixed_short("synthetic", bos, BOX, as_of=bar.times.available_at)
    assert signal
    (first,) = plan(signal, 339990)
    (second,) = plan(signal, 339980)
    assert (first.stop_ticks, first.target_ticks, second.stop_ticks, second.target_ticks) == (
        340020,
        339950,
        340020,
        339940,
    )
    assert first.stop_ticks - first.fill_ticks == 30
    assert first.stop_ticks - Decimal(340005) == 15
    assert plan(signal, 339990, tick_size=Decimal("0.03")) == ()


def test_short_exit_uses_ask_and_executable_prices_pay_spread_once():
    bar = candle("H4", START, Decimal(339990))
    bos = ObservedBreak(bar, Decimal(340000))
    at = bar.times.available_at
    signal = fixed_short("synthetic", bos, BOX, as_of=at)
    assert signal
    (trade,) = tick_backtest(
        (signal,),
        (
            ObservedQuote(at, 339990, 340005),
            ObservedQuote(at + timedelta(seconds=1), 340004, 340019),
            ObservedQuote(at + timedelta(seconds=2), 340005, 340020),
        ),
        scenario=Scenario("base", Decimal(1), 0, 0, Decimal(0), Decimal(0), timedelta()),
        account=ResearchAccount(PIP, Decimal(1), Decimal("0.01"), Decimal(1), Decimal(0)),
        pip_size=PIP,
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
        fixed_policy="OWNER_CANDIDATE",
    )
    assert (trade.reason, trade.exit_ticks, trade.exit_at) == (
        "STOP",
        340020,
        at + timedelta(seconds=2),
    )
    assert trade.net_cash == Decimal("-0.30")
    assert trade.total_cost_cash == Decimal("0.15")


def test_counter_buy_b_confirmation_is_separate_and_late_quote_does_not_rearm():
    def hour(value):
        return START + timedelta(hours=value)

    low = ConfirmedLow(Decimal(339500), hour(10), hour(12))
    for closed_hour, delay in ((11, 5400), (12, 1800)):
        previous = candle("H1", hour(closed_hour - 2), Decimal(340300), delay=0)
        bar = candle("H1", hour(closed_hour - 1), Decimal(340400), delay=delay)
        bos = ObservedBreak(bar, Decimal(340300), previous)
        at = bar.times.available_at
        assert at == hour(12) + timedelta(minutes=30)
        assert (
            fixed_counter_buy(
                "synthetic",
                low,
                bos,
                BOX,
                confirmation_quote=ObservedQuote(at, 340449, 340450),
                as_of=at,
            )
            is None
        )

    previous = candle("H1", hour(11), Decimal(340300), delay=0)
    bar = candle("H1", hour(12), Decimal(340400))
    bos = ObservedBreak(bar, Decimal(340300), previous)
    at = bar.times.available_at
    args = ("synthetic", low, bos, BOX)
    confirmation = ObservedQuote(at, 340449, 340450)
    assert fixed_counter_buy(*args, confirmation_quote=confirmation, as_of=hour(13)) is None
    for invalid in (
        replace(bos, previous_candle=None),
        replace(bos, previous_candle=candle("H1", hour(10), Decimal(340300))),
        replace(bos, previous_candle=candle("H1", hour(11), Decimal(340301))),
        replace(bos, previous_candle=candle("H1", hour(11), Decimal(340300), delay=3660)),
        replace(bos, candle=candle("H1", hour(12), Decimal(340300))),
    ):
        assert (
            fixed_counter_buy(
                "synthetic",
                low,
                invalid,
                BOX,
                confirmation_quote=confirmation,
                as_of=at,
            )
            is None
        )
    signal = fixed_counter_buy(*args, confirmation_quote=confirmation, as_of=at)
    assert signal and signal.available_at == at
    (fixed,) = plan(signal, 340450)
    assert (fixed.stop_ticks, fixed.target_ticks) == (340430, 340500)
    assert plan(signal, 340500) == ()
    assert (
        fixed_counter_buy(*args, confirmation_quote=ObservedQuote(at, 340485, 340500), as_of=at)
        is None
    )
    variants = plan_exits(
        signal,
        Decimal(340450),
        tick_size=PIP,
        pip_size=PIP,
        atr_ticks=Decimal(1000),
        atr_reward_multiple=Decimal(2),
        fixed_policy="OWNER_CANDIDATE",
    )
    assert [(p.portfolio, p.stop_ticks, p.target_ticks) for p in variants] == [
        ("FIXED", 340430, 340500),
        ("ATR_A", 339450, 342450),
        ("ATR_B", 339450, 342450),
    ]
    later = at + timedelta(minutes=1)
    assert (
        fixed_counter_buy(
            *args, confirmation_quote=ObservedQuote(later, 340449, 340450), as_of=later
        )
        is None
    )


def test_owner_short_atr_anchor_candidates_are_separate_from_fixed():
    bar = candle("H4", START, Decimal(339800))
    signal = fixed_short(
        "synthetic", ObservedBreak(bar, Decimal(340000)), BOX, as_of=bar.times.available_at
    )
    assert signal
    plans = plan_exits(
        signal,
        Decimal(339800),
        tick_size=PIP,
        pip_size=PIP,
        atr_ticks=Decimal(1000),
        atr_reward_multiple=Decimal(2),
        fixed_policy="OWNER_CANDIDATE",
    )
    assert [(p.portfolio, p.stop_ticks * PIP, p.target_ticks * PIP) for p in plans] == [
        ("FIXED", Decimal("3400.20"), Decimal("3397.60")),
        ("ATR_A", Decimal(3408), Decimal(3378)),
        ("ATR_B", Decimal(3410), Decimal(3378)),
    ]


def test_atr_uses_only_available_closed_h4_observations():
    bars = tuple(
        candle("H4", START + timedelta(hours=4 * i), Decimal(340000 + i)) for i in range(15)
    )
    last = bars[-1].times
    assert last_closed_h4_atr(bars, as_of=last.event_time, smoothing="sma_tr") is None
    assert last_closed_h4_atr(bars, as_of=last.available_at, smoothing="sma_tr") == Decimal(4)


def test_absolute_owner_short_price_and_gross_regression():
    bar = candle("H4", START, Decimal(340000))
    signal = fixed_short(
        "absolute-v1", ObservedBreak(bar, Decimal(340200)), BOX, as_of=bar.times.available_at
    )
    assert signal
    (fixed,) = plan_exits(
        signal,
        Decimal(340000),
        tick_size=PIP,
        pip_size=None,
        atr_ticks=None,
        atr_reward_multiple=None,
        fixed_policy="OWNER_ABSOLUTE_V1",
    )
    assert (fixed.stop_ticks * PIP, fixed.target_ticks * PIP) == (3422, 3360)
    units = Decimal(100) * Decimal("0.01")
    assert (fixed.fill_ticks - fixed.target_ticks) * PIP * units == 40
    assert (fixed.fill_ticks - fixed.stop_ticks) * PIP * units == -22


def test_absolute_owner_buy_anchors_stop_to_box_bottom():
    low = ConfirmedLow(Decimal(340200), START + timedelta(hours=8), START + timedelta(hours=10))
    bar = candle("H1", START + timedelta(hours=12), Decimal(340400))
    at = bar.times.available_at
    signal = fixed_counter_buy(
        "absolute-v1",
        low,
        ObservedBreak(
            bar, Decimal(340300), candle("H1", START + timedelta(hours=11), Decimal(340300))
        ),
        BOX,
        confirmation_quote=ObservedQuote(at, 340449, 340450),
        as_of=at,
    )
    assert signal
    (fixed,) = plan_exits(
        signal,
        Decimal(340450),
        tick_size=PIP,
        pip_size=None,
        atr_ticks=None,
        atr_reward_multiple=None,
        fixed_policy="OWNER_ABSOLUTE_V1",
    )
    assert (fixed.stop_ticks * PIP, fixed.target_ticks * PIP) == (3380, 3405)

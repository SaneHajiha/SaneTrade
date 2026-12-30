from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial

from packages.strategy_core.backtest import (
    MinuteQuote,
    ResearchAccount,
    RolloverEvent,
    SimulatedVenue,
    first_eligible_minute,
    m1_first_touch,
    resolve_minutes,
    tick_backtest,
)
from packages.strategy_core.costs import ObservedQuote, Rollover, Scenario
from packages.strategy_core.signals import Signal, plan_exits

BASE = datetime(2026, 3, 16, tzinfo=UTC)
SCENARIO = Scenario("base", Decimal(1), 0, 1, Decimal(1), Decimal(1), timedelta(seconds=2))
ACCOUNT = ResearchAccount(Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(8))
SIGNAL = Signal("synthetic-break", BASE, "LONG", 1, "trend", Decimal(100), Decimal(120))


def test_synthetic_tick_backtest_keeps_portfolios_independent_and_no_early_fill() -> None:
    quotes = (
        ObservedQuote(BASE + timedelta(seconds=1), 80, 82),
        ObservedQuote(BASE + timedelta(seconds=2), 99, 101),
        ObservedQuote(BASE + timedelta(seconds=3), 110, 112),
        ObservedQuote(BASE + timedelta(days=1), 141, 143),
    )
    rollover = RolloverEvent(
        BASE + timedelta(hours=1), Rollover(Decimal("-0.5"), 3), Rollover(Decimal("0.3"), 3)
    )
    args = {
        "scenario": SCENARIO,
        "account": ACCOUNT,
        "pip_size": Decimal("0.01"),
        "entry_atr_ticks": {"synthetic-break": Decimal(4)},
        "atr_reward_multiple": Decimal(2),
        "rollovers": (rollover,),
    }
    fixed, atr = tick_backtest((SIGNAL,), quotes, **args)
    assert (fixed.portfolio, atr.portfolio) == ("FIXED", "ATR")
    assert fixed.entry_at == atr.entry_at == quotes[1].available_at
    assert fixed.exit_at == quotes[3].available_at and atr.exit_at == quotes[2].available_at
    assert fixed.net_r == Decimal("1.775")
    assert atr.net_r == Decimal("0.3")
    assert (fixed.mfe_ticks, fixed.mae_ticks, fixed.net_cash, fixed.total_cost_cash) == (
        Decimal(39),
        Decimal(3),
        Decimal("35.5"),
        Decimal("6.5"),
    )
    assert (atr.mfe_ticks, atr.mae_ticks) == (Decimal(8), Decimal(3))
    partial_fixed, partial_atr = tick_backtest((SIGNAL,), quotes[:3], **args)
    assert partial_fixed.reason == "OPEN" and partial_fixed.net_cash is None
    assert (partial_fixed.mfe_ticks, partial_fixed.mae_ticks) == (Decimal(8), Decimal(3))
    assert partial_atr == atr
    assert (fixed, atr) == tick_backtest((SIGNAL,), quotes, **args)


def test_synthetic_m1_double_touch_cannot_pick_profitable_path() -> None:
    (plan,) = plan_exits(
        SIGNAL,
        Decimal(101),
        tick_size=Decimal("0.01"),
        pip_size=Decimal("0.01"),
        atr_ticks=None,
        atr_reward_multiple=None,
    )
    assert (
        m1_first_touch(plan, open_bid=101, high_bid=150, low_bid=75, spread_ticks=1) == "AMBIGUOUS"
    )
    assert m1_first_touch(plan, open_bid=75, high_bid=150, low_bid=75, spread_ticks=1) == "STOP"


def test_synthetic_fixed_stop_is_exposed_to_the_opening_spread() -> None:
    opened = BASE + timedelta(seconds=2)
    quotes = (
        ObservedQuote(opened, 80, 100),
        ObservedQuote(opened + timedelta(seconds=1), 141, 143),
    )
    (fixed,) = tick_backtest(
        (SIGNAL,),
        quotes,
        scenario=SCENARIO,
        account=ACCOUNT,
        pip_size=Decimal("0.01"),
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
    )
    assert fixed.reason == "STOP"
    assert fixed.entry_at == fixed.exit_at == opened
    assert fixed.net_cash == Decimal(-23)
    assert fixed.mae_ticks == 21 and fixed.mfe_ticks == 0


def test_synthetic_fill_uses_tradable_volume_margin_and_adverse_tick_rounding() -> None:
    opened = BASE + timedelta(seconds=2)
    closed = opened + timedelta(seconds=1)
    quotes = (ObservedQuote(opened, 99, 101), ObservedQuote(closed, 145, 147))
    venue = SimulatedVenue(
        Decimal("0.15"), Decimal("2.15"), Decimal("0.10"), Decimal(100), Decimal(95), 1
    )
    account = replace(ACCOUNT, lots=Decimal("0.99"), venue=venue)
    scenario = replace(SCENARIO, spread_multiplier=Decimal("0.5"))
    replay = partial(
        tick_backtest,
        (SIGNAL,),
        quotes,
        scenario=scenario,
        pip_size=Decimal("0.01"),
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
    )
    (result,) = replay(account=account)
    assert result.reason == "TARGET" and result.filled_lots == Decimal("0.95")
    assert (result.fill_ticks, result.exit_ticks) == (Decimal(101), Decimal(144))
    assert result.net_cash == Decimal("0.95") * (144 - 101 - 2)
    (low_margin,) = replay(account=replace(account, venue=replace(venue, free_margin=Decimal(94))))
    assert low_margin.rejection == "MARGIN" and low_margin.filled_lots is None
    (excess_volume,) = replay(account=replace(account, lots=Decimal(3)))
    assert excess_volume.rejection == "VOLUME"
    (protection,) = replay(account=replace(account, venue=replace(venue, stop_distance_ticks=20)))
    assert protection.rejection == "STOP_DISTANCE"


def test_synthetic_confirmation_expires_without_using_future_quotes() -> None:
    scenario = replace(SCENARIO, entry_window=timedelta(seconds=3))
    replay = partial(
        tick_backtest,
        (SIGNAL,),
        scenario=scenario,
        account=ACCOUNT,
        pip_size=Decimal("0.01"),
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
    )
    deadline = BASE + timedelta(seconds=3)
    assert replay((), observed_through=BASE + timedelta(seconds=2)) == ()
    (expired,) = replay((), observed_through=deadline)
    assert expired.rejection == "ENTRY_EXPIRED" and expired.entry_at is None
    (late,) = replay((ObservedQuote(deadline + timedelta(seconds=1), 190, 191),))
    assert late == expired
    (at_boundary,) = replay((ObservedQuote(deadline, 100, 101),))
    assert at_boundary.reason == "OPEN" and at_boundary.entry_at == deadline


def test_pending_fill_is_cancelled_at_invalidation_before_or_on_first_quote() -> None:
    first = BASE + timedelta(seconds=2)
    replay = partial(
        tick_backtest,
        (SIGNAL,),
        (ObservedQuote(first, 100, 101),),
        scenario=replace(SCENARIO, entry_delay=timedelta(seconds=2)),
        cancel_pending_on_rule_exit=True,
        account=ACCOUNT,
        pip_size=Decimal("0.01"),
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
    )
    for invalidated_at in (BASE + timedelta(seconds=1), first):
        (rejected,) = replay(rule_exits={SIGNAL.breakout_id: invalidated_at})
        assert rejected.rejection == "ENTRY_INVALIDATED"
        assert rejected.entry_at is None and rejected.fill_ticks is None
    (entered,) = replay(rule_exits={SIGNAL.breakout_id: first + timedelta(seconds=1)})
    assert entered.entry_at == first and entered.rejection is None


def test_synthetic_m1_delay_and_ambiguous_path_are_causal() -> None:
    (plan,) = plan_exits(
        SIGNAL,
        Decimal(101),
        tick_size=Decimal("0.01"),
        pip_size=Decimal("0.01"),
        atr_ticks=None,
        atr_reward_multiple=None,
    )
    delayed = BASE + timedelta(minutes=1)
    bars = (
        MinuteQuote(BASE, delayed, 101, 105, 95, 1),
        MinuteQuote(delayed, delayed + timedelta(minutes=1), 101, 155, 75, 1),
    )
    chosen = first_eligible_minute(bars, BASE, timedelta(seconds=30))
    assert chosen == bars[1]
    answer = resolve_minutes(plan, bars, entry_at=delayed)
    assert answer.reason == "AMBIGUOUS" and answer.requires_tick
    assert answer.executable_ticks is None and answer.available_at == bars[-1].available_at

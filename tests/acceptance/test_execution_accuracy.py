from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.strategy_core.backtest import (
    MinuteQuote,
    ResearchAccount,
    SimulatedVenue,
    grid_plan,
    replacement_constraint,
    resolve_minutes,
    tick_backtest,
)
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.signals import ExitPlan, Signal

START = datetime(2026, 11, 12, 10, tzinfo=UTC)
SHORT = Signal(
    "synthetic", START, "SHORT", 1, "trend", Decimal(10000), Decimal(10150), Decimal(10002)
)
SCENARIO = Scenario("base", Decimal(1), 1, 1, Decimal(3), Decimal(3), timedelta(0))
ACCOUNT = ResearchAccount(Decimal(".01"), Decimal(1), Decimal(".01"), Decimal(1000), Decimal(30))
VENUE = SimulatedVenue(
    Decimal(".01"), Decimal(1), Decimal(".01"), Decimal(100), Decimal(1000), 2, 5
)


def replay(quotes, **kwargs):
    return tick_backtest(
        (SHORT,),
        quotes,
        scenario=SCENARIO,
        account=ACCOUNT,
        pip_size=None,
        entry_atr_ticks={"synthetic": Decimal("41.25")},
        atr_reward_multiple=Decimal(2),
        rollovers=(),
        fixed_policy="OWNER_ABSOLUTE_V1",
        fixed_distances=(Decimal(".40"), Decimal(".75")),
        audit_geometry=True,
        **kwargs,
    )


@pytest.mark.parametrize(("exit_ask", "reason"), [(9918, "TARGET"), (10070, "STOP")])
def test_tick_gap_fills_first_executable_quote_and_counts_cost_once(exit_ask, reason):
    entry = ObservedQuote(START, 10001, 10006)
    tick = ObservedQuote(START + timedelta(seconds=1), exit_ask - 5, exit_ask)
    fixed, *_ = replay((entry, tick))
    assert fixed.reason == reason
    assert fixed.exit_ticks == exit_ask + 1
    assert fixed.net_cash == (fixed.fill_ticks - fixed.exit_ticks) * Decimal(".01") - Decimal(".06")
    assert fixed.gross_cash - fixed.total_cost_cash == fixed.net_cash
    assert fixed.geometry.realized_reward_risk == fixed.net_cash / fixed.initial_risk_cash
    assert fixed.geometry.bos_distance_ticks == 2


def test_preserves_analytic_atr_and_research_filter_is_opt_in():
    quotes = (
        ObservedQuote(START, 10001, 10006),
        ObservedQuote(START + timedelta(seconds=1), 9913, 9918),
    )
    _, atr_a, atr_b = replay(quotes, normalize_levels=True)
    assert (atr_a.stop_ticks, atr_b.stop_ticks, atr_a.target_ticks) == (10041, 10043, 9918)
    assert atr_a.geometry.raw_stop_ticks == Decimal("10041.25")
    assert atr_a.geometry.raw_target_ticks == Decimal("9917.50")
    _, baseline, _ = replay(quotes)
    assert baseline.target_ticks == Decimal("9917.50") and baseline.reason == "OPEN"
    assert baseline.geometry.grid_target_ticks == 9918
    filtered, *_ = replay(quotes, min_reward_risk=Decimal(2))
    assert filtered.rejection == "MIN_REWARD_RISK" and filtered.geometry.planned_reward_risk < 2
    assert replay(quotes)[0].reason == "TARGET"


def test_replay_stages_differ_with_the_same_tape_and_freeze_does_not_change_exit():
    plan = ExitPlan(SHORT, "FIXED", Decimal(10000), Decimal("10042.9"), Decimal("9924.2"))
    assert grid_plan(plan).stop_ticks == 10042 and grid_plan(plan).target_ticks == 9925
    long = replace(
        plan,
        signal=replace(SHORT, side="LONG"),
        stop_ticks=Decimal("9924.2"),
        target_ticks=Decimal("10042.9"),
    )
    assert grid_plan(long).stop_ticks == 9925 and grid_plan(long).target_ticks == 10042
    proposed = replace(plan, stop_ticks=Decimal(10047))
    assert replacement_constraint(plan, proposed, Decimal(10040), VENUE) == "FREEZE_DISTANCE"
    assert replacement_constraint(plan, proposed, Decimal(10030), VENUE) is None
    assert (
        replacement_constraint(
            plan, replace(plan, stop_ticks=Decimal(10031)), Decimal(10030), VENUE
        )
        == "STOP_DISTANCE"
    )
    first = ObservedQuote(START, 10001, 10006)
    target = ObservedQuote(START + timedelta(seconds=5), 9913, 9918)
    stop = ObservedQuote(START + timedelta(seconds=7), 10060, 10065)
    protection = grid_plan(plan)
    minute = MinuteQuote(
        START, START + timedelta(minutes=1), first.bid_ticks, stop.bid_ticks, target.bid_ticks, 5
    )
    assert resolve_minutes(protection, (minute,), entry_at=START).reason == "AMBIGUOUS"
    assert replay((first, target, stop))[0].reason == "TARGET"

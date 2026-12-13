from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.strategy_core.signals import (
    CounterObservation,
    CounterPolicy,
    CounterState,
    counter_step,
    plan_exits,
    trend_signal,
)
from packages.strategy_core.structure import BoxVersion

BASE = datetime(2026, 3, 16, tzinfo=UTC)
BOX = BoxVersion(1, "DOWN", 50, 80, Decimal(65), None, BASE, 0)


def test_synthetic_countertrend_return_needs_new_confirmation() -> None:
    policy = CounterPolicy("SYNTHETIC", "M15", 3, Decimal(2), False)
    state = CounterState("synthetic-break")
    inputs = (
        (52, None, True),
        (65, "M15", False),
        (60, "M15", False),
        (60, None, False),
        (61, "M15", False),
        (62, "M15", False),
    )
    phases = []
    signals = []
    for i, (price, frame, touched) in enumerate(inputs, 1):
        stamp = BASE + timedelta(minutes=15 * i)
        state, output = counter_step(
            state,
            CounterObservation(stamp, 1, Decimal(price), Decimal(price), touched, frame),
            BOX,
            policy,
        )
        phases.append(state.phase)
        if output:
            signals.append(output)
    assert phases == ["B_TOUCHED", "WAIT_RETURN", "B_TOUCHED", "B_TOUCHED", "ENTRY", "ENTRY"]
    assert len(signals) == 1 and signals[0].side == "LONG"


def test_open_parameters_and_distinct_hypothetical_exits() -> None:
    policy = CounterPolicy("OPEN", "M15", 3, Decimal(2), False)
    stamp = BASE + timedelta(hours=4)
    state, signal = counter_step(
        CounterState("synthetic-break"),
        CounterObservation(stamp, 1, Decimal(52), Decimal(52), True, None),
        BOX,
        policy,
    )
    assert state.phase == "IDLE" and signal is None
    candidate = trend_signal("synthetic-break", stamp, Decimal(49), Decimal(48), Decimal(2), BOX)
    assert candidate and candidate.side == "SHORT"
    assert (
        plan_exits(
            candidate,
            Decimal(48),
            tick_size=Decimal("0.01"),
            pip_size=None,
            atr_ticks=Decimal(5),
            atr_reward_multiple=None,
        )
        == ()
    )
    fixed, atr = plan_exits(
        candidate,
        Decimal(48),
        tick_size=Decimal("0.01"),
        pip_size=Decimal("0.01"),
        atr_ticks=Decimal(5),
        atr_reward_multiple=Decimal(2),
    )
    assert (fixed.stop_ticks, fixed.target_ticks) == (68, 8)
    assert (atr.stop_ticks, atr.target_ticks) == (53, 38)


def test_synthetic_countertrend_expiry_and_invalidation() -> None:
    policy = CounterPolicy("SYNTHETIC", "H1", 3, Decimal(2), False)
    stamp = BASE + timedelta(hours=20)
    item = CounterObservation(stamp, 5, Decimal(61), Decimal(61), False, "H1")
    pending = CounterState("synthetic-break", "B_TOUCHED", first_confirmation=2)
    expired, result = counter_step(pending, item, BOX, policy)
    assert result is None and expired.phase == "EXPIRED"
    invalid, result = counter_step(pending, replace(item, invalidated=True), BOX, policy)
    assert result is None and invalid.phase == "INVALIDATED"

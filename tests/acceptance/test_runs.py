from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.runs import RunPolicy, RunState, step

START = datetime(2026, 3, 16, tzinfo=UTC)
POLICY = RunPolicy("B", 5, Decimal("0.1"), "immediate_prev", False, None, None, False)


def synthetic_bars() -> tuple[BarClosed, ...]:
    candles = (
        (110, 111, 99, 100),
        (105, 106, 94, 95),
        (100, 134, 100, 132),
        (120, 125, 92, 94),
        (92, 100, 87, 89),
        (88, 95, 84, 85),
    )
    return tuple(
        BarClosed(EventTimes(end, end, end), end - timedelta(hours=4), *prices)
        for i, prices in enumerate(candles, start=1)
        for end in (START + timedelta(hours=4 * i),)
    )


def test_synthetic_run_confirms_only_at_fifth_counted_close() -> None:
    state = RunState()
    bars = synthetic_bars()
    for bar in bars[:-1]:
        state, events = step(state, bar, POLICY)
        assert not events
    state, events = step(state, bars[-1], POLICY)
    (event,) = events
    assert event.direction == "DOWN"
    assert event.available_at == bars[-1].times.available_at
    assert (event.boundary_ticks, event.span, event.skipped) == (84, 6, 1)
    assert event.largest_opposite_rally_ticks == 40
    assert state.down.count == 0


def test_synthetic_reset_variants_and_span() -> None:
    policies = (
        replace(POLICY, variant="A"),
        replace(POLICY, variant="C", opposite_reset_body_ratio=Decimal("0.5")),
        replace(POLICY, max_span=5),
    )
    for policy in policies:
        state = RunState()
        for bar in synthetic_bars():
            state, events = step(state, bar, policy)
            assert not events
        assert state.down.count > 0
        assert state.reset_structure().down.count == 0
        assert state.reset_structure().prior == state.prior


def test_synthetic_run_is_symmetric_under_price_reflection() -> None:
    state = RunState()
    reversed_state = RunState()
    for bar in synthetic_bars():
        mirrored = replace(
            bar,
            open_ticks=300 - bar.open_ticks,
            high_ticks=300 - bar.low_ticks,
            low_ticks=300 - bar.high_ticks,
            close_ticks=300 - bar.close_ticks,
        )
        state, normal = step(state, bar, POLICY)
        reversed_state, reflected = step(reversed_state, mirrored, POLICY)
        assert len(normal) == len(reflected)
    falling = normal[0]
    assert reflected[0] == replace(
        falling,
        direction="UP",
        boundary_ticks=216,
        counted_high=300 - falling.counted_low,
        counted_low=300 - falling.counted_high,
        body_high=300 - falling.body_low,
        body_low=300 - falling.body_high,
    )


def test_long_run_span_reports_full_interleaving_and_expires_at_exact_cap():
    prices = []
    for index in range(5):
        low = 100 - 5 * index
        prices.append((low + 12, low + 13, low, low + 1))
        if index < 4:
            prices.extend([(140, 142, 138, 140)] * 8)
    tape = [
        BarClosed(EventTimes(end, end, end), end - timedelta(hours=4), *bar)
        for i, bar in enumerate(prices, 1)
        for end in (START + timedelta(hours=4 * i),)
    ]
    completed = []
    for limit in (None, 36, 37):
        policy = replace(POLICY, max_span=limit)
        state = RunState()
        result = []
        for bar in tape:
            state, events = step(state, bar, policy)
            result.extend(events)
        completed.append(
            [(event.span, event.skipped) for event in result if event.direction == "DOWN"]
        )
    assert completed == [[(37, 32)], [], [(37, 32)]]

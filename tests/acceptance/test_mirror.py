from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st
from test_backtest import ACCOUNT, BASE, SIGNAL
from test_structure import POLICY, candle, seed

from packages.strategy_core.backtest import tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario, estimate_cost
from packages.strategy_core.structure import step_structure

AXIS = 1000


def direction(value):
    return {"UP": "DOWN", "DOWN": "UP", None: None}[value]


def reflect_bar(bar):
    return replace(
        bar,
        open_ticks=AXIS - bar.open_ticks,
        close_ticks=AXIS - bar.close_ticks,
        high_ticks=AXIS - bar.low_ticks,
        low_ticks=AXIS - bar.high_ticks,
    )


def reflect_box(box):
    if box is None:
        return None
    return replace(
        box,
        direction=direction(box.direction),
        lower=AXIS - box.upper,
        upper=AXIS - box.lower,
        initial_midpoint=AXIS - box.initial_midpoint,
        prior_midpoint=AXIS - box.prior_midpoint if box.prior_midpoint is not None else None,
    )


@given(st.lists(st.tuples(*(st.integers(30, 95) for _ in range(4))), min_size=1, max_size=30))
def test_synthetic_structure_reflects_candles_and_box_versions(tape):
    left = seed()
    right = replace(
        left,
        trend="UP",
        active=reflect_box(left.active),
        runs=replace(left.runs, prior=reflect_bar(left.runs.prior)),
    )
    for i, (opening, a, b, close) in enumerate(tape, 1):
        bar = candle(i, opening, max(opening, a, b, close), min(opening, a, b, close), close)
        left, events = step_structure(left, bar, POLICY, atr_ticks=None)
        right, mirrored = step_structure(right, reflect_bar(bar), POLICY, atr_ticks=None)
        assert [
            (
                e.kind,
                e.phase,
                e.sequence,
                e.available_at,
                direction(e.direction),
                reflect_box(e.box),
            )
            for e in events
        ] == [(e.kind, e.phase, e.sequence, e.available_at, e.direction, e.box) for e in mirrored]
        assert right.trend == direction(left.trend) and right.active == reflect_box(left.active)


def test_synthetic_fixed_and_atr_reflect_with_executable_spread_and_known_costs():
    mirrored = replace(
        SIGNAL,
        side="SHORT",
        reference_price=AXIS - SIGNAL.reference_price,
        midpoint=AXIS - SIGNAL.midpoint,
    )
    for spread, fee in ((0, Decimal(0)), (2, Decimal(1))):
        quotes = tuple(
            ObservedQuote(BASE + timedelta(seconds=i), bid, bid + spread)
            for i, bid in enumerate((99, 110, 142), 1)
        )
        reflected = tuple(
            ObservedQuote(q.available_at, AXIS - q.ask_ticks, AXIS - q.bid_ticks) for q in quotes
        )
        scenario = Scenario("base", Decimal(1), int(fee), int(fee), fee, fee, timedelta())
        settings = dict(
            scenario=scenario,
            account=ACCOUNT,
            pip_size=Decimal("0.01"),
            entry_atr_ticks={SIGNAL.breakout_id: Decimal(4)},
            atr_reward_multiple=Decimal(2),
            rollovers=(),
        )
        left = tick_backtest((SIGNAL,), quotes, **settings)
        right = tick_backtest((mirrored,), reflected, **settings)
        assert len(left) == len(right) == 2
        for long, short in zip(left, right, strict=True):
            assert (long.reason, long.entry_at, long.exit_at, long.net_r) == (
                short.reason,
                short.entry_at,
                short.exit_at,
                short.net_r,
            )
            assert long.fill_ticks is not None and short.fill_ticks == AXIS - long.fill_ticks
        comparison = estimate_cost(
            scenario=scenario,
            side="LONG",
            signal_available_at=BASE,
            entry=quotes[0],
            exit_quote=quotes[-1],
            tick_value_per_lot=Decimal(1),
            lots=Decimal(1),
            risk_cash=Decimal(20),
            rollovers=(),
        )
        assert comparison.total_cost_cash == spread + fee * 4

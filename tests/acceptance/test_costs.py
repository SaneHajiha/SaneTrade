from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.strategy_core.costs import ObservedQuote, Rollover, Scenario, estimate_cost

SIGNAL = datetime(2026, 3, 16, tzinfo=UTC)
BASE = Scenario("base", Decimal(1), 1, 2, Decimal(1), Decimal("1.5"), timedelta(seconds=2))


def test_synthetic_cost_scenarios_and_break_even() -> None:
    for multiplier, name, spread in (
        (Decimal("0.5"), "low", Decimal(5)),
        (Decimal(1), "base", Decimal(10)),
        (Decimal(2), "high", Decimal(20)),
    ):
        scenario = replace(BASE, name=name, spread_multiplier=multiplier)
        result = estimate_cost(
            scenario=scenario,
            side="LONG",
            signal_available_at=SIGNAL,
            entry=ObservedQuote(SIGNAL + timedelta(seconds=2), 100, 104),
            exit_quote=ObservedQuote(SIGNAL + timedelta(days=1), 110, 116),
            tick_value_per_lot=Decimal(1),
            lots=Decimal(2),
            risk_cash=Decimal(20),
            rollovers=(Rollover(Decimal("-0.5"), 3),),
        )
        assert result.mid_move_ticks == 11
        assert (result.spread_cash, result.slippage_cash, result.commission_cash) == (spread, 6, 5)
        assert result.swap_cash_delta == -3
        assert result.net_cash == 22 - (spread + 14)
        assert result.net_r == result.net_cash / 20
        assert result.break_even_move_ticks == (spread + 14) / 2
        assert result.scenario == scenario


def test_synthetic_cost_never_uses_an_early_quote() -> None:
    with pytest.raises(ValueError, match="delay"):
        estimate_cost(
            scenario=BASE,
            side="SHORT",
            signal_available_at=SIGNAL,
            entry=ObservedQuote(SIGNAL + timedelta(seconds=1), 100, 104),
            exit_quote=ObservedQuote(SIGNAL + timedelta(seconds=4), 90, 92),
            tick_value_per_lot=Decimal(1),
            lots=Decimal(1),
            risk_cash=Decimal(20),
            rollovers=(),
        )

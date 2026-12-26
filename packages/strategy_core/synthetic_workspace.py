"""Reproducible, code-only fixture shared by workspace and isolated research tools."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from random import Random

from packages.strategy_core.backtest import ReplayTrade, ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.signals import Signal


def simulate(
    seed: int,
    candidate: int,
    *,
    spread_ticks: int,
    fee_minor: int,
    atr_ticks: int,
) -> tuple[ReplayTrade, ReplayTrade]:
    start = datetime(2026, 3, 16, tzinfo=UTC)
    rng = Random(f"SYNTHETIC:{seed}")  # noqa: S311 - reproducible scenario
    prices = (99, *(rng.randint(82, 145) for _ in range(24)), 145)
    quotes = tuple(
        ObservedQuote(start + timedelta(seconds=index), price, price + spread_ticks)
        for index, price in enumerate(prices, 1)
    )
    fee = Decimal(fee_minor) / 10
    multiple = Decimal(1) + Decimal(candidate) / 1000
    fixed, atr = tick_backtest(
        (Signal("workspace-synthetic-v1", start, "LONG", 1, "trend", Decimal(100), Decimal(120)),),
        quotes,
        scenario=Scenario("base", Decimal(1), 0, 0, fee, fee, timedelta()),
        account=ResearchAccount(Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(8)),
        pip_size=Decimal("0.01"),
        entry_atr_ticks={"workspace-synthetic-v1": Decimal(atr_ticks)},
        atr_reward_multiple=multiple,
        rollovers=(),
    )
    return fixed, atr

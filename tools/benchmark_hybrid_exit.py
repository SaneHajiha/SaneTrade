"""Time a bounded synthetic M1/Tick and cost workload on the reference path."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import perf_counter

from packages.strategy_core.backtest import MinuteQuote
from packages.strategy_core.costs import ObservedQuote, Scenario, estimate_cost
from packages.strategy_core.minute_tick_replay import TickMinute, resolve_m1_tick
from packages.strategy_core.signals import ExitPlan, Signal


def benchmark(trials: int, spread: int) -> dict[str, object]:
    if not 100 <= trials <= 1000 or not 1 <= spread <= 100:
        raise ValueError("Synthetic pilot accepts 100..1000 trials and 1..100 ticks of spread")
    start = datetime(2026, 3, 5, tzinfo=UTC)
    closed = start + timedelta(minutes=1)
    timings: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    digest = hashlib.sha256()
    cost_trials = 0
    scenarios = (
        Scenario("low", Decimal(1), 0, 0, Decimal(0), Decimal(0), timedelta()),
        Scenario("base", Decimal(1), 1, 1, Decimal("0.5"), Decimal("0.5"), timedelta()),
        Scenario("high", Decimal(1), 3, 3, Decimal(1), Decimal(1), timedelta()),
    )
    for i in range(trials):
        begin = perf_counter()
        entry = ObservedQuote(start, 1000, 1000 + spread)
        fill = Decimal(entry.ask_ticks)
        signal = Signal(str(i), start, "LONG", 1, "trend", Decimal(1000), Decimal(1200))
        low, high = i + 850, i + 1080
        low, high = min(low, 960), max(high, 1060 + spread)
        plan = ExitPlan(signal, "ATR", fill, fill - spread - 20, fill + 30 + i % 30)
        bar = MinuteQuote(start, closed, entry.bid_ticks, high, low, spread)
        prices = (low, high) if i % 2 else (high, low)
        quotes = (entry,) + tuple(
            ObservedQuote(start + timedelta(seconds=index), price, price + spread)
            for index, price in enumerate(prices, 1)
        )
        ticks = () if i % 5 == 0 else (TickMinute(start, closed, quotes),)
        timings["prepare"] += perf_counter() - begin

        begin = perf_counter()
        result = resolve_m1_tick(plan, (bar,), ticks, entry_at=start, as_of=closed)
        timings["resolve_m1_tick"] += perf_counter() - begin
        sources[result.source] += 1
        outcomes[result.reason] += 1
        digest.update(f"{i}:{result.source}:{result.reason}:{result.exit_side_ticks}\n".encode())
        if result.execution_quote is not None:
            begin = perf_counter()
            for scenario in scenarios:
                cost = estimate_cost(
                    scenario=scenario,
                    side="LONG",
                    signal_available_at=start,
                    entry=entry,
                    exit_quote=result.execution_quote,
                    tick_value_per_lot=Decimal(1),
                    lots=Decimal(1),
                    risk_cash=Decimal(20),
                    rollovers=(),
                )
                digest.update(
                    f"{scenario.name}:{cost.net_cash}:{cost.break_even_move_ticks}\n".encode()
                )
            timings["cost_t0"] += perf_counter() - begin
            cost_trials += 1
    counts = {"prepare": trials, "resolve_m1_tick": trials, "cost_t0": cost_trials}
    return {
        "provenance": "SYNTHETIC",
        "trials": trials,
        "spread_ticks": spread,
        "sources": dict(sources),
        "outcomes": dict(outcomes),
        "costed_tick_trials": cost_trials,
        "scenarios_per_tick_trial": len(scenarios),
        "stage_timings": {
            key: {"seconds": seconds, "trials_per_hour": counts[key] * 3600 / seconds}
            for key, seconds in timings.items()
        },
        "result_sha256": digest.hexdigest(),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--trials", type=int, required=True)
    cli.add_argument("--spread-ticks", type=int, required=True)
    args = cli.parse_args()
    print(json.dumps(benchmark(args.trials, args.spread_ticks)))

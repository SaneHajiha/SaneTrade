"""Execute a synthetic contest with common fixed research exits and costs."""

import hashlib
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from random import Random

from packages.data.timebase import EventTimes
from packages.strategy_core.backtest import ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.events import BarClosed
from packages.strategy_core.replay_benchmarks import (
    Replay,
    baseline_tapes,
    empirical_upper_tail,
    extended_tapes,
    holm_family,
    matched_entry_null,
    summarize,
)

type RecordTrial = Callable[[str, int | None, int], None]


def _tracked_null(replay: Replay, name: str, seed: int, record: RecordTrial) -> Replay:
    from packages.strategy_core.backtest import ReplayTrade
    from packages.strategy_core.signals import Signal

    index = 0

    def execute(signals: tuple[Signal, ...]) -> tuple[ReplayTrade, ...]:
        nonlocal index
        record(name, index, seed)
        index += 1
        return replay(signals)

    return execute


def experiment(
    seed: int, repetitions: int, *, extended: bool = False, record: RecordTrial | None = None
) -> dict[str, object]:
    if not 1 <= repetitions <= 2000:
        raise ValueError("Invalid contest repetition budget")
    rng = Random(seed)  # noqa: S311 - bounded synthetic research
    start = datetime(2026, 3, 16, tzinfo=UTC)
    price = 1000
    bars: list[BarClosed] = []
    quotes: list[ObservedQuote] = []
    for index in range(130):
        opened = start + timedelta(minutes=index)
        ceiled = opened + timedelta(minutes=1)
        previous = price
        price += rng.randint(-24, 24)
        bars.append(
            BarClosed(
                EventTimes(ceiled, ceiled, ceiled),
                opened,
                previous,
                max(previous, price) + 1,
                min(previous, price) - 1,
                price,
            )
        )
        quotes.append(ObservedQuote(ceiled + timedelta(seconds=1), price, price + 2))
    tape = tuple(bars)
    baselines = {str(name): values for name, values in baseline_tapes(tape, lookback=8).items()}
    if extended:
        higher = tuple(
            BarClosed(
                tape[i + 3].times,
                tape[i].opened_at,
                tape[i].open_ticks,
                max(item.high_ticks for item in tape[i : i + 4]),
                min(item.low_ticks for item in tape[i : i + 4]),
                tape[i + 3].close_ticks,
            )
            for i in range(0, len(tape) - 3, 4)
        )
        baselines.update(
            {str(name): values for name, values in extended_tapes(tape, higher, lookback=8).items()}
        )
    replay = partial(
        tick_backtest,
        quotes=tuple(quotes),
        account=ResearchAccount(Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(12)),
        scenario=Scenario("base", Decimal(1), 0, 1, Decimal(1), Decimal(1), timedelta(seconds=1)),
        pip_size=Decimal("0.01"),
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
    )
    summaries = {}
    for name, signals in baselines.items():
        if record is not None:
            record(name, None, seed)
        summaries[name] = summarize(replay(signals), len(signals))
    null = {}
    for name, signals in baselines.items():
        # Use a distinct random stream from tape generation and every other strategy.
        stream = hashlib.sha256(f"matched-entry:{seed}:{name}".encode()).digest()
        null_seed = int.from_bytes(stream[:8], "big") % 2**63
        null[name] = (
            matched_entry_null(
                tape,
                signals,
                _tracked_null(replay, name, null_seed, record) if record is not None else replay,
                lookback=8,
                seed=null_seed,
                repetitions=repetitions,
            )
            if signals
            else ()
        )
    tails = {name: empirical_upper_tail(summaries[name], draws) for name, draws in null.items()}
    return {
        "provenance": "SYNTHETIC",
        "seed": seed,
        "baseline_summaries": {name: asdict(summary) for name, summary in summaries.items()},
        "matched_entry_null": {
            name: [asdict(item) for item in draws] for name, draws in null.items()
        },
        "synthetic_exploratory_tails": tails,
        "synthetic_holm_adjusted_tails": holm_family(tails),
        "decision": "NO_CANDIDATE",
        "decision_reason": "No preregistered independent test or verified out-of-sample data",
    }

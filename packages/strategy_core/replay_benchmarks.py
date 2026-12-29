"""Causal entry controls evaluated through the caller's common research replay."""

from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from random import Random
from typing import Literal

from packages.strategy_core.backtest import ReplayTrade
from packages.strategy_core.events import BarClosed
from packages.strategy_core.runs import RunPolicy
from packages.strategy_core.signals import Side, Signal
from packages.strategy_core.structure import StructurePolicy, StructureState, step_structure

type Baseline = Literal["momentum", "range_break", "mean_reversion"]
type Extension = Literal["trend", "volatility_break", "mtf_structure", "ensemble"]
type Replay = Callable[[tuple[Signal, ...]], tuple[ReplayTrade, ...]]

BASELINES: tuple[Baseline, ...] = ("momentum", "range_break", "mean_reversion")


def _validate(tape: tuple[BarClosed, ...], lookback: int) -> None:
    if not 2 <= lookback < len(tape):
        raise ValueError("The lookback must leave at least one baseline observation")
    if any(
        left.times.available_at >= right.times.available_at
        for left, right in zip(tape, tape[1:], strict=False)
    ):
        raise ValueError("Control observations must be strictly ordered by availability")


def _entry(name: str, index: int, bar: BarClosed, side: Side) -> Signal:
    return Signal(
        f"{name}-{index}",
        bar.times.available_at,
        side,
        0,
        "trend",
        Decimal(bar.close_ticks),
        Decimal(bar.close_ticks),
    )


def baseline_tapes(
    tape: tuple[BarClosed, ...], *, lookback: int
) -> dict[Baseline, tuple[Signal, ...]]:
    _validate(tape, lookback)
    results: dict[Baseline, list[Signal]] = {name: [] for name in BASELINES}
    for index in range(lookback, len(tape)):
        bar = tape[index]
        history = tape[index - lookback : index]
        low = min(item.low_ticks for item in history)
        high = max(item.high_ticks for item in history)
        momentum = bar.close_ticks - history[0].close_ticks
        breakout = 1 if bar.close_ticks > high else -1 if bar.close_ticks < low else 0
        mean_gap = sum(item.close_ticks for item in history) - bar.close_ticks * lookback
        for name, direction in zip(BASELINES, (momentum, breakout, mean_gap), strict=True):
            if direction:
                results[name].append(_entry(name, index, bar, "LONG" if direction > 0 else "SHORT"))
    return {name: tuple(entries) for name, entries in results.items()}


def extended_tapes(
    tape: tuple[BarClosed, ...], higher: tuple[BarClosed, ...], *, lookback: int
) -> dict[Extension, tuple[Signal, ...]]:
    """Research-only entry rules. Higher structure is read only after publication."""
    _validate(tape, lookback)
    if lookback < 4:
        raise ValueError("Extended baselines require at least four observations")
    if any(
        left.times.available_at >= right.times.available_at
        for left, right in zip(higher, higher[1:], strict=False)
    ):
        raise ValueError("Higher-frame observations must be strictly increasing")
    policy = StructurePolicy(
        RunPolicy("A", 5, Decimal(".1"), "immediate_prev", True, None, None, False),
        "G1",
        "ignore",
        "wick",
        None,
        None,
        None,
    )
    state = StructureState()
    higher_trends: list[int] = []
    higher_times = [bar.times.available_at for bar in higher]
    for bar in higher:
        state, _ = step_structure(state, bar, policy, atr_ticks=None)
        higher_trends.append(1 if state.trend == "UP" else -1 if state.trend == "DOWN" else 0)

    results: dict[Extension, list[Signal]] = {
        "trend": [],
        "volatility_break": [],
        "mtf_structure": [],
        "ensemble": [],
    }
    names: tuple[Extension, ...] = ("trend", "volatility_break", "mtf_structure", "ensemble")

    def sign(value: int) -> int:
        return (value > 0) - (value < 0)

    for index in range(lookback, len(tape)):
        bar = tape[index]
        group = tape[index - lookback : index]
        half = lookback // 2
        fast = sum(item.close_ticks for item in group[-half:])
        slow = sum(item.close_ticks for item in group)
        trend = sign(fast * lookback - slow * half)
        momentum = sign(bar.close_ticks - group[0].close_ticks)
        upper, lower = max(item.high_ticks for item in group), min(item.low_ticks for item in group)
        breakout = 1 if bar.close_ticks > upper else -1 if bar.close_ticks < lower else 0
        width = bar.high_ticks - bar.low_ticks
        volatility = (
            breakout
            if width * lookback > sum(item.high_ticks - item.low_ticks for item in group)
            else 0
        )
        known = bisect_right(higher_times, bar.times.available_at) - 1
        mtf = breakout if known >= 0 and higher_trends[known] == breakout else 0
        ensemble = sign(trend + momentum + breakout) if abs(trend + momentum + breakout) >= 2 else 0
        for name, direction in zip(names, (trend, volatility, mtf, ensemble), strict=True):
            if direction:
                results[name].append(_entry(name, index, bar, "LONG" if direction > 0 else "SHORT"))
    return {name: tuple(signals) for name, signals in results.items()}


@dataclass(frozen=True)
class ReplaySummary:
    outcomes: int
    settled: int
    net_r: Decimal | None
    attempted_entries: int


def summarize(trades: tuple[ReplayTrade, ...], attempted_entries: int) -> ReplaySummary:
    net = tuple(trade.net_r for trade in trades if trade.net_r is not None)
    return ReplaySummary(
        len(trades), len(net), sum(net, Decimal(0)) if net else None, attempted_entries
    )


def matched_entry_null(
    tape: tuple[BarClosed, ...],
    candidate: tuple[Signal, ...],
    replay: Replay,
    *,
    lookback: int,
    seed: int,
    repetitions: int,
) -> tuple[ReplaySummary, ...]:
    """Keep side counts and budget fixed. Repeat selection without reading price changes."""
    _validate(tape, lookback)
    if (
        not 1 <= repetitions <= 2000
        or not 1 <= len(candidate) <= len(tape) - lookback
        or len(candidate) * repetitions > 200_000
    ):
        raise ValueError("Invalid matched-entry experiment budget")
    rng = Random(seed)  # noqa: S311 - reproducible research randomization
    directions = [record.side for record in candidate]
    observations = []
    for _ in range(repetitions):
        selection = sorted(rng.sample(range(lookback, len(tape)), k=len(candidate)))
        rng.shuffle(directions)
        randomized = tuple(
            _entry("null", index, tape[index], side)
            for index, side in zip(selection, directions, strict=True)
        )
        observations.append(summarize(replay(randomized), len(randomized)))
    return tuple(observations)


def empirical_upper_tail(
    observed: ReplaySummary, draws: tuple[ReplaySummary, ...]
) -> Decimal | None:
    if observed.net_r is None or not draws or any(row.net_r is None for row in draws):
        return None
    statistic = observed.net_r
    at_least = sum(row.net_r >= statistic for row in draws if row.net_r is not None)
    return Decimal(at_least + 1) / (len(draws) + 1)


def holm_family[Name: str](values: dict[Name, Decimal | None]) -> dict[Name, Decimal | None]:
    """Keep unknown tests in the declared family while returning no p-value for them."""
    ordered = sorted((value, name) for name, value in values.items() if value is not None)
    result: dict[Name, Decimal | None] = dict.fromkeys(values)
    lower_bound = Decimal(0)
    for rank, (value, name) in enumerate(ordered):
        if not value.is_finite() or not 0 <= value <= 1:
            raise ValueError("Invalid probability")
        lower_bound = min(Decimal(1), max(lower_bound, (len(values) - rank) * value))
        result[name] = lower_bound
    return result

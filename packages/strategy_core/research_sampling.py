"""Temporal leakage controls and deterministic, parallel Monte Carlo simulation."""

import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import combinations
from random import Random

from packages.data.timebase import utc


@dataclass(frozen=True)
class Label:
    entry: datetime
    exit: datetime

    def __post_init__(self) -> None:
        entry, exit = utc(self.entry), utc(self.exit)
        if exit < entry:
            raise ValueError("A research label cannot end before entry")
        object.__setattr__(self, "entry", entry)
        object.__setattr__(self, "exit", exit)


@dataclass(frozen=True)
class Fold:
    train: tuple[int, ...]
    test: tuple[int, ...]
    purged: tuple[int, ...]


def _validate_labels(labels: tuple[Label, ...], embargo: timedelta) -> None:
    if embargo < timedelta() or any(
        x.entry > y.entry for x, y in zip(labels, labels[1:], strict=False)
    ):
        raise ValueError("Expected chronological entries and nonnegative embargo")


def anchored_walk_forward(
    labels: tuple[Label, ...],
    *,
    minimum_train: int,
    test_size: int,
    purge: timedelta,
) -> tuple[Fold, ...]:
    _validate_labels(labels, purge)
    if minimum_train < 1 or test_size < 1:
        raise ValueError("Training and test segment sizes must be positive")
    folds = []
    for boundary in range(minimum_train, len(labels), test_size):
        earliest = labels[boundary].entry - purge
        train = tuple(i for i in range(boundary) if labels[i].exit < earliest)
        purged = tuple(i for i in range(boundary) if labels[i].exit >= earliest)
        test = tuple(range(boundary, min(len(labels), boundary + test_size)))
        if train:
            folds.append(Fold(train, test, purged))
    return tuple(folds)


def combinatorial_purged(
    labels: tuple[Label, ...],
    *,
    groups: int,
    test_groups: int,
    embargo: timedelta,
) -> tuple[Fold, ...]:
    _validate_labels(labels, embargo)
    if not 1 <= test_groups < groups <= len(labels):
        raise ValueError("Unsupported combinatorial split")
    fold_size = len(labels) // groups
    boundaries = tuple(
        range(i * fold_size, (i + 1) * fold_size if i + 1 < groups else len(labels))
        for i in range(groups)
    )
    folds = []
    for held in combinations(boundaries, test_groups):
        test = tuple(i for interval in held for i in interval)
        test_set = set(test)
        ranges = tuple(
            (labels[segment.start].entry, max(labels[i].exit for i in segment) + embargo)
            for segment in held
        )
        train = []
        purged = []
        for i, label in enumerate(labels):
            if i in test_set:
                continue
            if any(label.entry <= close and label.exit >= opened for opened, close in ranges):
                purged.append(i)
            else:
                train.append(i)
        folds.append(Fold(tuple(train), test, tuple(purged)))
    return tuple(folds)


@dataclass(frozen=True)
class MonteCarloPolicy:
    paths: int
    horizon: int
    block_size: int
    seed: int
    return_noise_sd: float
    cost_increment_r: float
    drop_probability: float
    gap_probability: float
    gap_cost_r: float

    def __post_init__(self) -> None:
        if self.paths < 10_000 or min(self.block_size, self.horizon) < 1:
            raise ValueError("Expected at least 10,000 paths and positive block and horizon sizes")
        if not all(
            math.isfinite(value) and value >= 0
            for value in (self.return_noise_sd, self.cost_increment_r, self.gap_cost_r)
        ) or not (0 <= self.drop_probability <= 1 and 0 <= self.gap_probability <= 1):
            raise ValueError("Invalid Monte Carlo assumptions")


@dataclass(frozen=True)
class PathResult:
    total_r: float
    max_drawdown_r: float


@dataclass(frozen=True)
class Simulation:
    policy: MonteCarloPolicy
    expected_r_interval_95: tuple[float, float]
    drawdown_r_95th: float
    paths: int


def _run_chunk(args: tuple[tuple[float, ...], MonteCarloPolicy, range]) -> tuple[PathResult, ...]:
    observed, policy, indices = args
    block = min(policy.block_size, len(observed))
    results = []
    for index in indices:
        rng = Random(f"SaneTrade-MC-v1:{policy.seed}:{index}")  # noqa: S311 — reproducible research
        value = peak = max_dd = 0.0
        for first in range(0, policy.horizon, block):
            start = rng.randrange(0, len(observed) - block + 1)
            for position in range(min(block, policy.horizon - first)):
                if rng.random() < policy.drop_probability:
                    continue
                draw = observed[start + position]
                noise = rng.normalvariate(0, policy.return_noise_sd)
                gap = policy.gap_cost_r if rng.random() < policy.gap_probability else 0.0
                value += draw + noise - policy.cost_increment_r - gap
                peak = max(peak, value)
                max_dd = max(max_dd, peak - value)
        results.append(PathResult(value, max_dd))
    return tuple(results)


def simulate(observed: tuple[float, ...], policy: MonteCarloPolicy, *, workers: int) -> Simulation:
    if (
        not observed
        or not all(math.isfinite(value) for value in observed)
        or not 1 <= workers <= 16
    ):
        raise ValueError("Expected finite source returns and 1–16 processing workers")
    chunk = math.ceil(policy.paths / workers)
    entries = [
        (observed, policy, range(i, min(i + chunk, policy.paths)))
        for i in range(0, policy.paths, chunk)
    ]
    if workers == 1:
        results = _run_chunk(entries[0])
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = tuple(item for group in pool.map(_run_chunk, entries) for item in group)
    totals = sorted(item.total_r for item in results)
    draws = sorted(item.max_drawdown_r for item in results)
    lower = totals[int(0.025 * (len(totals) - 1))]
    upper = totals[int(0.975 * (len(totals) - 1))]
    drawdown = draws[int(0.95 * (len(draws) - 1))]
    return Simulation(policy, (lower, upper), drawdown, len(results))

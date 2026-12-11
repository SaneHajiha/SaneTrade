"""Selection-aware diagnostics over chronological research returns."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations
from statistics import NormalDist, fmean, stdev

NORMAL = NormalDist()
EULER = 0.5772156649015329


@dataclass(frozen=True)
class SharpeEvidence:
    sharpe: float
    skew: float
    kurtosis: float
    samples: int


def sharpe_evidence(returns: Sequence[float]) -> SharpeEvidence | None:
    if len(returns) < 3 or not all(math.isfinite(value) for value in returns):
        return None
    mean = fmean(returns)
    sample_dev = stdev(returns)
    if sample_dev == 0:
        return None
    population_dev = sample_dev * math.sqrt((len(returns) - 1) / len(returns))
    normalized = [(value - mean) / population_dev for value in returns]
    return SharpeEvidence(
        mean / sample_dev,
        fmean(value**3 for value in normalized),
        fmean(value**4 for value in normalized),
        len(returns),
    )


def probabilistic_sharpe(
    stats: SharpeEvidence,
    benchmark: float,
    *,
    effective_n: float,
) -> float | None:
    if not math.isfinite(benchmark) or not 1 < effective_n <= stats.samples:
        return None
    variance = 1 - stats.skew * stats.sharpe + (stats.kurtosis - 1) * stats.sharpe**2 / 4
    if variance <= 0 or not math.isfinite(variance):
        return None
    return NORMAL.cdf((stats.sharpe - benchmark) * math.sqrt((effective_n - 1) / variance))


@dataclass(frozen=True)
class Deflation:
    benchmark: float
    probability: float | None
    independent_trials: int


def deflated_sharpe(
    stats: SharpeEvidence,
    *,
    effective_n: float,
    independent_trials: int,
    null_sharpe_sd: float,
) -> Deflation:
    if independent_trials < 1 or not math.isfinite(null_sharpe_sd) or null_sharpe_sd < 0:
        raise ValueError("Invalid trial count or Sharpe dispersion")
    threshold = 0.0
    if independent_trials > 1:
        n = independent_trials
        threshold = null_sharpe_sd * (
            (1 - EULER) * NORMAL.inv_cdf(1 - 1 / n) + EULER * NORMAL.inv_cdf(1 - 1 / (n * math.e))
        )
    return Deflation(
        threshold,
        probabilistic_sharpe(stats, threshold, effective_n=effective_n),
        independent_trials,
    )


@dataclass(frozen=True)
class Overfitting:
    probability: float | None
    evaluated_splits: int
    skipped_splits: int


def cscv_pbo(candidates: tuple[tuple[float, ...], ...], *, blocks: int) -> Overfitting:
    """Combinatorially symmetric selection using ranks from independent complementary rows."""
    if not 2 <= len(candidates) or not 4 <= blocks <= 16 or blocks % 2:
        raise ValueError("Expected multiple candidates and an even block count in 4–16")
    size = len(candidates[0])
    if (
        size < 2 * blocks
        or size % blocks
        or any(
            len(row) != size or not all(math.isfinite(value) for value in row) for row in candidates
        )
    ):
        raise ValueError("PBO requires aligned finite returns in equal chronological blocks")
    stride = size // blocks
    failures = evaluated = skipped = 0
    all_blocks = set(range(blocks))
    for training in combinations(range(blocks), blocks // 2):
        validation = sorted(all_blocks - set(training))

        def rank_inputs(partition: Sequence[int]) -> list[SharpeEvidence | None]:
            return [
                sharpe_evidence(
                    [value for i in partition for value in row[i * stride : (i + 1) * stride]]
                )
                for row in candidates
            ]

        train = rank_inputs(training)
        test = rank_inputs(validation)
        if any(value is None for value in train + test):
            skipped += 1
            continue
        first = [value.sharpe for value in train if value is not None]
        second = [value.sharpe for value in test if value is not None]
        # Candidate order is fixed by preregistration. Tied OOS positions use a midrank.
        best = max(range(len(first)), key=first.__getitem__)
        selection = second[best]
        rank = (
            sum(value < selection for value in second)
            + (sum(value == selection for value in second) + 1) / 2
        )
        failures += rank / (len(second) + 1) <= 0.5
        evaluated += 1
    return Overfitting(failures / evaluated if evaluated else None, evaluated, skipped)


def ideal_null_target_probability(stop_ticks: int, target_ticks: int) -> float:
    """Fair unit-step walk, no fees, no timeout. Monte Carlo is needed outside that model."""
    if stop_ticks < 1 or target_ticks < 1:
        raise ValueError("Both absorbing barriers must be positive")
    return stop_ticks / (stop_ticks + target_ticks)

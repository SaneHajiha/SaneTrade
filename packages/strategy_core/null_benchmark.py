"""Reproducible negative control for the fair, unit-step research model."""

from dataclasses import dataclass
from math import exp, lgamma, log, log1p, sqrt
from random import Random
from statistics import NormalDist
from typing import Literal

from packages.strategy_core.inference import ideal_null_target_probability


@dataclass(frozen=True)
class NullBenchmark:
    provenance: Literal["SYNTHETIC"]
    seed: int
    experiments: int
    paths_per_experiment: int
    expected_target_probability: float
    targets: int
    stops: int
    censored: int
    rejection_rate: float | None
    rejection_interval: tuple[float, float] | None
    reason: Literal["CENSORED_PATHS"] | None


def _binomial_threshold(paths: int, probability: float, alpha: float) -> int:
    tail = 0.0
    for successes in range(paths, -1, -1):
        tail += exp(
            lgamma(paths + 1)
            - lgamma(successes + 1)
            - lgamma(paths - successes + 1)
            + successes * log(probability)
            + (paths - successes) * log1p(-probability)
        )
        if tail > alpha:
            return successes + 1
    raise ArithmeticError("Invalid binomial tail")


def _wilson(count: int, total: int, confidence: float) -> tuple[float, float]:
    z = NormalDist().inv_cdf((1 + confidence) / 2)
    proportion = count / total
    denominator = 1 + z**2 / total
    center = (proportion + z**2 / (2 * total)) / denominator
    radius = z * sqrt(proportion * (1 - proportion) / total + z**2 / (4 * total**2)) / denominator
    return max(0.0, center - radius), min(1.0, center + radius)


def fair_walk_control(
    *,
    seed: int,
    experiments: int,
    paths_per_experiment: int,
    horizon_steps: int,
    stop_ticks: int,
    target_ticks: int,
    alpha: float,
    confidence: float,
) -> NullBenchmark:
    """Run independent tapes against the analytic null using an exact one-sided test."""
    probability = ideal_null_target_probability(stop_ticks, target_ticks)
    if (
        not 0 < alpha < 1
        or not 0 < confidence < 1
        or min(experiments, paths_per_experiment, horizon_steps) < 1
        or experiments * paths_per_experiment * horizon_steps > 100_000_000
    ):
        raise ValueError("Invalid test settings or unbounded experiment")
    threshold = _binomial_threshold(paths_per_experiment, probability, alpha)
    rng = Random(seed)  # noqa: S311 - reproducible synthetic price tapes
    targets = stops = censored = rejected = 0
    for _ in range(experiments):
        successes = 0
        for _ in range(paths_per_experiment):
            position = 0
            for _ in range(horizon_steps):
                position += 1 if rng.getrandbits(1) else -1
                if position == target_ticks:
                    successes += 1
                    break
                if position == -stop_ticks:
                    stops += 1
                    break
            else:
                censored += 1
        targets += successes
        rejected += successes >= threshold
    return NullBenchmark(
        "SYNTHETIC",
        seed,
        experiments,
        paths_per_experiment,
        probability,
        targets,
        stops,
        censored,
        None if censored else rejected / experiments,
        None if censored else _wilson(rejected, experiments, confidence),
        "CENSORED_PATHS" if censored else None,
    )

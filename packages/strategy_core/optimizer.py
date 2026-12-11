"""Reproducible, bounded synthetic grid trials with resumable results."""

import hashlib
import math
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from random import Random
from typing import Literal

from packages.strategy_core.structure import wire

type ParameterRow = tuple[tuple[str, float], ...]
type Score = Callable[[ParameterRow, tuple[float, ...]], float]


@dataclass(frozen=True)
class OptimizationPlan:
    study: str
    stage: Literal["train", "validation"]
    seed: int
    candidates: tuple[ParameterRow, ...]


@dataclass(frozen=True)
class GridCheckpoint:
    identity: str
    scores: tuple[tuple[ParameterRow, float], ...]


def stable_plateau(
    results: GridCheckpoint, *, allowed_drop: float, minimum_neighbours: int
) -> ParameterRow | None:
    """Select a resilient point using adjacent axis levels of the observed grid."""
    if not math.isfinite(allowed_drop) or allowed_drop < 0 or minimum_neighbours < 1:
        raise ValueError("Plateau sensitivity requires explicit tolerances")
    if not results.scores:
        return None
    names = tuple(name for name, _ in results.scores[0][0])
    samples = {tuple(value for _, value in row): objective for row, objective in results.scores}
    if len(samples) != len(results.scores) or any(
        tuple(name for name, _ in row) != names
        or not math.isfinite(objective)
        or not all(math.isfinite(value) for _, value in row)
        for row, objective in results.scores
    ):
        raise ValueError("Sensitivity requires one consistent finite grid")
    axes = tuple(sorted(set(axis)) for axis in zip(*samples, strict=True))
    nearby = [
        {value: axis[max(0, i - 1) : i] + axis[i + 1 : i + 2] for i, value in enumerate(axis)}
        for axis in axes
    ]
    qualifying = []
    for coordinates, point in samples.items():
        neighbours = [
            coordinates[:i] + (value,) + coordinates[i + 1 :]
            for i, coordinate in enumerate(coordinates)
            for value in nearby[i][coordinate]
        ]
        if len(neighbours) < minimum_neighbours or not all(row in samples for row in neighbours):
            continue
        floor = min(samples[row] for row in neighbours)
        if floor >= point - allowed_drop:
            qualifying.append((min(point, floor), point, coordinates))
    if not qualifying:
        return None
    _, _, best = max(qualifying)
    return tuple(zip(names, best, strict=True))


def _measure(work: tuple[Score, ParameterRow, tuple[float, ...]]) -> tuple[ParameterRow, float]:
    score, row, sample = work
    result = score(row, sample)
    if not math.isfinite(result):
        raise ValueError("Nonfinite optimization metric")
    return row, result


def optimize_grid(
    plan: OptimizationPlan,
    sample: tuple[float, ...],
    score: Score,
    *,
    evaluator_sha256: str,
    budget: int,
    workers: int,
    resume: GridCheckpoint | None = None,
) -> GridCheckpoint:
    if (
        not plan.study
        or plan.stage not in ("train", "validation")
        or not 1 <= budget <= 1000
        or not 1 <= workers <= 16
        or not sample
        or not all(math.isfinite(value) for value in sample)
        or len(evaluator_sha256) != 64
        or any(c not in "abcdef0123456789" for c in evaluator_sha256)
    ):
        raise ValueError("Invalid search limits or optimization partition")
    if len(plan.candidates) > 1000 or any(
        not key or not math.isfinite(value) for row in plan.candidates for key, value in row
    ):
        raise ValueError("Invalid or oversized search space")
    candidates = sorted({tuple(sorted(row)) for row in plan.candidates})
    if not candidates or any(
        not row or len({key for key, _ in row}) != len(row) for row in candidates
    ):
        raise ValueError("Each candidate must have unique, explicit parameter names")
    Random(plan.seed).shuffle(candidates)  # noqa: S311 — reproducible search order
    identity = hashlib.sha256(
        wire(
            {
                "study": plan.study,
                "stage": plan.stage,
                "seed": plan.seed,
                "candidates": candidates,
                "sample": sample,
                "evaluator": evaluator_sha256,
            }
        )
    ).hexdigest()
    existing = () if resume is None else resume.scores
    if resume is not None and (
        resume.identity != identity
        or tuple(row for row, _ in existing) != tuple(candidates[: len(existing)])
        or not all(math.isfinite(metric) for _, metric in existing)
    ):
        raise ValueError("Search checkpoint does not match the pinned optimizer plan")
    todo = [(score, row, sample) for row in candidates[len(existing) : len(existing) + budget]]
    if workers == 1 or len(todo) <= 1:
        completed = tuple(map(_measure, todo))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            completed = tuple(pool.map(_measure, todo))
    return GridCheckpoint(identity, existing + completed)

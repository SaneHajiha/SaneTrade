"""Compare pure and NJIT boundary screening. Run in the optional Numba environment."""

import argparse
import hashlib
import json
import platform
import statistics
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

import numpy as np
from numba import njit

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.runs import RunPolicy, RunState
from packages.strategy_core.structure import (
    BoxVersion,
    StructurePolicy,
    StructureState,
    boundary_flags,
    step_structure,
    wire,
)

compiled_flags = njit(cache=False, fastmath=False)(boundary_flags)


def replay(draws: np.ndarray) -> tuple[np.ndarray, int]:
    return _screen(draws, compiled_flags)


@njit(cache=False, fastmath=False)
def _screen(rows, kernel):
    observed = np.empty((len(rows), 5), dtype=np.bool_)
    for index in range(len(rows)):
        a, b, c, d, e, f, side = rows[index]
        observed[index, :] = kernel(a, b, c, d, e, f, bool(side))
    return observed, len(rows)


def independent_reference(rows: np.ndarray) -> np.ndarray:
    sample = np.asarray(rows)
    opening, high, low, close, near, far, direction = sample.T
    down = direction.astype(bool)
    mirrored = np.where(down, -1, 1)
    opposite_extreme = np.where(down, high, low)
    same_extreme = np.where(down, low, high)
    return np.column_stack(
        (
            close * mirrored > near * mirrored,
            close * mirrored < far * mirrored,
            opposite_extreme * mirrored < far * mirrored,
            same_extreme * mirrored > near * mirrored,
            opening * mirrored > near * mirrored,
        )
    )


def _structural_prefix(count: int) -> str:
    rng = Random(247)  # noqa: S311 - fixed synthetic tape
    policy = StructurePolicy(
        RunPolicy("B", 5, Decimal("0.1"), "immediate_prev", False, None, None, False),
        "G1",
        "count_as_bos",
        "wick",
        None,
        None,
        None,
    )
    instant = datetime(2026, 3, 16, tzinfo=UTC)
    output = hashlib.sha256()
    for index in range(count):
        opened_at = instant + timedelta(minutes=index * 3)
        stamp = opened_at + timedelta(minutes=1)
        closed = stamp + timedelta(minutes=1)
        state = StructureState(
            runs=RunState(1, BarClosed(EventTimes(stamp, stamp, stamp), opened_at, 60, 67, 55, 60)),
            trend="DOWN",
            active=BoxVersion(1, "DOWN", 50, 80, Decimal(65), None, stamp, 1),
            version=1,
        )
        values = [rng.randint(42, 91) for _ in range(4)]
        bar = BarClosed(
            EventTimes(closed, closed, closed),
            stamp,
            values[0],
            max(values),
            min(values),
            values[3],
        )
        fast_state, fast_events = step_structure(
            state, bar, policy, atr_ticks=None, kernel=compiled_flags
        )
        current, events = step_structure(state, bar, policy, atr_ticks=None)
        reference = wire([asdict(current), [asdict(event) for event in events]])
        actual = wire([asdict(fast_state), [asdict(event) for event in fast_events]])
        if actual != reference:
            raise ValueError(f"Different canonical replay state at event {index}")
        output.update(reference)
    return output.hexdigest()


def _stateful_replay(rows: np.ndarray) -> dict[str, int | str | float]:
    """Compare every event and state on an uninterrupted tape across candidate policies."""
    digest = hashlib.sha256()
    event_count = 0
    transitions: set[str] = set()
    started = perf_counter()
    origin = datetime(2026, 3, 16, tzinfo=UTC)
    modes = ("count_as_bos", "require_body_cross", "ignore")
    for mode in modes:
        policy = StructurePolicy(
            RunPolicy("B", 3, Decimal("0.1"), "last_counted", False, 15, None, False),
            "G1",
            mode,
            "touch",
            12,
            None,
            None,
        )
        pure = fast = StructureState()
        for index, row in enumerate(rows):
            closed = origin + timedelta(minutes=index + 1)
            opened = closed - timedelta(minutes=1)
            opening, high, low, close = map(int, row[:4])
            bar = BarClosed(EventTimes(closed, closed, closed), opened, opening, high, low, close)
            pure, pure_events = step_structure(pure, bar, policy, atr_ticks=None)
            fast, compiled_events = step_structure(
                fast, bar, policy, atr_ticks=None, kernel=compiled_flags
            )
            expected = wire([asdict(pure), [asdict(event) for event in pure_events]])
            actual = wire([asdict(fast), [asdict(event) for event in compiled_events]])
            if actual != expected:
                raise ValueError(f"Sequential replay diverged at {mode} event {index}")
            transitions.update(event.kind for event in pure_events)
            event_count += len(pure_events)
            digest.update(expected)
    return {
        "candles_per_policy": len(rows),
        "compared_states": len(rows) * len(modes),
        "compared_events": event_count,
        "transitions": ",".join(sorted(transitions)),
        "sha256": digest.hexdigest(),
        "comparison_seconds": perf_counter() - started,
    }


def _stage(rows: np.ndarray) -> dict[str, int | float]:
    timings: list[float] = []
    start_cpu = process_time()
    for _ in range(5):
        start = perf_counter()
        observed, count = replay(rows)
        timings.append(perf_counter() - start)
        if count != len(rows):
            raise ValueError("Missing compiled observations")
    if not np.array_equal(independent_reference(rows), observed):
        raise ValueError("Independent boundary oracle disagrees")
    if any(
        tuple(flags) != boundary_flags(*map(int, row[:6]), bool(row[6]))
        for row, flags in zip(rows, observed, strict=True)
    ):
        raise ValueError("Pure boundary implementation disagrees")
    with TemporaryDirectory(prefix="sanetrade-njit-") as directory:
        file = Path(directory) / "checkpoint.npy"
        start = perf_counter()
        np.save(file, observed, allow_pickle=False)
        written = perf_counter() - start
        start = perf_counter()
        restored = np.load(file, allow_pickle=False)
        read = perf_counter() - start
        if not np.array_equal(restored, observed):
            raise ValueError("Benchmark checkpoint did not recover")
        checkpoint_bytes = file.stat().st_size
    return {
        "rows": len(rows),
        "wall_median_seconds": statistics.median(timings),
        "cpu_seconds_with_parity": process_time() - start_cpu,
        "input_bytes": rows.nbytes,
        "output_bytes": observed.nbytes,
        "checkpoint_bytes": checkpoint_bytes,
        "checkpoint_write_seconds": written,
        "checkpoint_read_seconds": read,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-rows", choices=(1_000, 10_000, 100_000), type=int, default=10_000)
    parser.add_argument("--output", type=Path, required=True)
    settings = parser.parse_args()
    draws = np.random.default_rng(247).integers(50, 150, size=(settings.max_rows, 7))
    lo, hi = draws[:, :4].min(axis=1), draws[:, :4].max(axis=1)
    draws[:, 1], draws[:, 2] = hi, lo
    draws[:, 6] %= 2
    replay(draws[:1])
    if not compiled_flags.nopython_signatures:
        raise RuntimeError("The fixed integer kernel was not compiled in nopython mode")
    stages = [_stage(draws[:size]) for size in (1_000, 10_000, 100_000) if size <= len(draws)]
    result = {
        "provenance": "SYNTHETIC",
        "scope": "boundary_screening_only",
        "platform": platform.platform(),
        "versions": {package: version(package) for package in ("numba", "numpy", "llvmlite")},
        "stages": stages,
        "body_replay_cases": 1000,
        "body_replay_sha256": _structural_prefix(1000),
        "stateful_replay": _stateful_replay(draws[: min(len(draws), 10_000)]),
    }
    settings.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

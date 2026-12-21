"""Audit closed-bar parity with research-numba.lock in an isolated runtime."""

import argparse
import hashlib
import json
import math
import time
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random

import numba
import numpy as np

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.geometry import Box, PriorRange
from packages.strategy_core.runs import RunConfirmed, RunLeg, RunPolicy, RunState
from packages.strategy_core.structure import (
    BoxVersion,
    Candidate,
    StructureEvent,
    StructurePolicy,
    StructureState,
    step_structure,
    wire,
)
from tools.structure_flat import KINDS, STATUS, WIDTH, reduce_tape
from tools.structure_reference import encode, reference

fast = numba.njit(reduce_tape)
epoch = datetime(1970, 1, 1, tzinfo=UTC)
limit = 10**9


def stamp(value):
    return (value - epoch) // timedelta(microseconds=1)


def pack(policy, tape):
    r = policy.runs
    if not 0 <= r.doji_body_ratio <= 1:
        raise ValueError("Invalid doji")
    p = [
        "ABC".index(r.variant),
        r.count,
        *r.doji_body_ratio.as_integer_ratio(),
        int(r.inside_ref == "immediate_prev"),
        int(r.inside_strict),
        r.max_span or 0,
        int(r.reset_on_stall),
        ("G1", "G2", "G2b", "G3").index(policy.geometry),
        ("ignore", "count_as_bos", "require_body_cross").index(policy.gap),
        ("wick", "close", "touch").index(policy.mitigation),
        policy.max_box_age or 0,
        *(r.opposite_reset_body_ratio or Decimal(0)).as_integer_ratio(),
    ]
    if max(p) > limit:
        raise ValueError("Unsupported int64 policy precision")
    rows = np.zeros((len(tape) + 1, 10), dtype=np.int64)
    prev = None
    floor, cap = policy.min_height_atr, policy.max_height_atr
    if any(v is not None and (not v.is_finite() or v < 0) for v in (floor, cap)) or (
        floor is not None and cap is not None and floor > cap
    ):
        raise ValueError("Invalid height policy")
    for i, (bar, atr, history) in enumerate(tape, 1):
        times = bar.times
        if prev and (prev.event_time >= times.event_time or prev.available_at > times.available_at):
            raise ValueError("Bar chronology")
        prev = times
        at = stamp(times.available_at)
        prior = stamp(history.available_at) if history else 0
        prices = [
            bar.open_ticks,
            bar.high_ticks,
            bar.low_ticks,
            bar.close_ticks,
            history.low if history else 0,
            history.high if history else 0,
        ]
        if (
            at <= 0
            or (history and prior <= 0)
            or any(type(x) is not int or abs(x) > limit for x in prices)
        ):
            raise ValueError("Unsupported time or price domain")
        lo, hi = 0, 2 * limit
        if floor is not None or cap is not None:
            if atr is None or not atr.is_finite() or atr <= 0:
                hi = -1
            else:
                if floor is not None:
                    lo = math.ceil(min(atr * floor, Decimal(2 * limit + 1)))
                if cap is not None:
                    hi = math.floor(min(atr * cap, Decimal(2 * limit)))
        rows[i] = [*prices[:4], at, prior, *prices[4:], lo, hi]
    return rows, np.array(p, dtype=np.int64)


def unpack(policy, tape, state, events, previous):
    def at(i):
        return tape[i - 1][0].times.available_at

    def direction(d):
        return "UP" if d == 1 else "DOWN" if d == -1 else None

    def box(data):
        d, lo, hi, v, created, initial, old, has_old, status = data
        return (
            BoxVersion(
                v,
                direction(d),
                lo,
                hi,
                Decimal(initial) / 2,
                Decimal(old) / 2 if has_old else None,
                at(created),
                created,
                STATUS[status],
            )
            if d
            else None
        )

    def leg(data):
        last, start, count, skips, rally, high, low, top, base = data
        return (
            RunLeg(
                tape[last - 1][0], start - 1, count, skips, rally, at(start), high, low, top, base
            )
            if last
            else RunLeg()
        )

    def run(data, d):
        end, start, extreme, skips, rally, high, low, top, base = data
        return (
            RunConfirmed(
                d, at(end), extreme, end - start + 1, skips, rally, at(start), high, low, top, base
            )
            if end
            else None
        )

    s = state.tolist()
    trend, version, seq, broken, i = s[:5]
    d, lo, hi, j = s[41:45]
    pending = (
        Candidate(direction(d), Box(lo, hi, Decimal(lo + hi) / 2, policy.geometry, at(j)))
        if d
        else None
    )
    result = StructureState(
        RunState(i, tape[i - 1][0], leg(s[5:14]), leg(s[14:23])),
        direction(trend),
        box(s[45:]),
        pending,
        run(s[23:32], "UP"),
        run(s[32:41], "DOWN"),
        broken or None,
        version,
        seq,
    )
    fingerprint = hashlib.sha256(wire(asdict(previous))).hexdigest()
    ledger = tuple(
        StructureEvent(
            k + 1, fingerprint, at(i), KINDS[row[0]], row[1], direction(row[2]), box(row[3:])
        )
        for k, row in enumerate(events[previous.sequence : seq].tolist(), previous.sequence)
    )
    return result, ledger


def fixture(seed, i, size):
    rng = Random(seed + 100003 * i)  # noqa: S311
    choice = rng.choice
    origin = datetime(2026, 1, 1, tzinfo=UTC)
    variant = "ABC"[i % 3]
    policy = StructurePolicy(
        RunPolicy(
            variant,
            choice([2, 2, 3, 4]),
            Decimal(choice(["0", "0.1", "0.33"])),
            choice(["last_counted", "immediate_prev"]),
            bool(i % 2),
            choice([None, 5]),
            Decimal("0.5") if variant == "C" else None,
            variant == "C" and bool(i % 2),
        ),
        ("G1", "G2", "G2b", "G3")[i % 4],
        ("ignore", "count_as_bos", "require_body_cross")[i // 4 % 3],
        ("wick", "close", "touch")[i // 12 % 3],
        choice([None, 2, 4]),
        choice([None, Decimal(1)]),
        choice([None, Decimal(6)]),
    )
    tape = []
    for j in range(1, size + 1):
        t = origin + timedelta(minutes=j)
        avail = t + timedelta(minutes=(j % 2 if i % 5 == 1 else 0))
        values = [rng.randint(80, 120) for _ in range(4)]
        bar = BarClosed(
            EventTimes(t, avail, avail),
            t - timedelta(minutes=1),
            values[0],
            max(values),
            min(values),
            values[1],
        )
        tape.append((bar, choice([None, Decimal("7.5")]), PriorRange(origin, 119, 81)))
    return policy, tape


def check(seed, count, size):
    trail = hashlib.sha256()
    kinds = set()
    emitted = 0
    for i in range(count):
        policy, tape = fixture(seed, i, size)
        rows, p = pack(policy, tape)
        states = np.zeros((len(rows), WIDTH), np.int64)
        events = np.zeros((12 * size, 12), np.int64)
        a, b = states.copy(), events.copy()
        n = fast(rows, p, states, events, True)
        emitted += n
        if (
            n != reduce_tape(rows, p, a, b, True)
            or not np.array_equal(states, a)
            or not np.array_equal(events, b)
        ):
            raise AssertionError(("flat", seed, i))
        prior = StructureState()
        for j, (bar, atr, history) in enumerate(tape, 1):
            kwargs = dict(atr_ticks=atr, prior_range=history)
            oracle = reference(prior, bar, policy, **kwargs)
            pure = step_structure(prior, bar, policy, **kwargs)
            got = unpack(policy, tape, states[j], events, prior)
            digest = hashlib.sha256(encode(got[0])).digest()
            if (
                got != pure
                or got != oracle
                or any(
                    hashlib.sha256(wire(asdict(x[0]))).digest() != digest for x in (pure, oracle)
                )
            ):
                raise AssertionError(("semantic", seed, i, j, got, pure))
            trail.update(digest)
            for event in got[1]:
                kinds.add(event.kind)
                trail.update(wire(asdict(event)))
            prior = got[0]
        if n != prior.sequence:
            raise AssertionError("event count")
    return dict(
        seed=seed,
        tapes=count,
        bars=size * count,
        events=emitted,
        missing=sorted(set(KINDS[1:]) - kinds),
        state_and_event_chain=trail.hexdigest(),
        source_sha256=hashlib.sha256(
            Path(__file__).with_name("structure_flat.py").read_bytes()
        ).hexdigest(),
    )


def bench(n):
    policy, tape = fixture(247, 0, 23000)
    rows, p = pack(policy, tape)
    scratch = np.zeros((1, WIDTH), np.int64)
    events = np.zeros((12, 12), np.int64)
    trace = np.zeros((len(rows), WIDTH), np.int64)
    ledger = np.zeros((12 * len(rows), 12), np.int64)
    expected = fast(rows, p, trace, ledger, True)
    start = time.perf_counter()
    for _ in range(n):
        scratch.fill(0)
        if fast(rows, p, scratch, events, False) != expected or not np.array_equal(
            scratch[0], trace[-1]
        ):
            raise AssertionError("non-tracing parity")
    elapsed = time.perf_counter() - start
    return dict(
        scope="H4 structure only, repeated tape, excludes packing/fees/M1/IO",
        repeats=n,
        bars_per_replay=23000,
        seconds=elapsed,
        bars_per_second=n * 23000 / elapsed,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tapes", type=int, default=72)
    parser.add_argument("--size", type=int, default=70)
    parser.add_argument("--repeat", type=int, default=20)
    args = parser.parse_args()
    print(
        json.dumps(
            dict(
                provenance="SYNTHETIC",
                audit=check(247, args.tapes, args.size),
                benchmark=bench(args.repeat),
                numba=numba.__version__,
                jit=not numba.config.DISABLE_JIT,
            )
        )
    )

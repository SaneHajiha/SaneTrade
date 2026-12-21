"""Stateful deterministic differential test on generated research-only tapes."""

import hashlib
import json
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from random import Random

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.geometry import PriorRange
from packages.strategy_core.runs import RunPolicy
from packages.strategy_core.structure import StructurePolicy, StructureState, step_structure, wire
from tools.structure_reference import encode, reference

KINDS = set(
    (
        "BOS BOS_OPPOSITE CHOCH_WARN RUN_CONFIRMED BOX_SUPERSEDED LIFT BOX_CREATED "
        "MITIGATION MITIGATION_AMBIGUOUS BOX_CONFIRMED "
        "BOX_INVALIDATED BOX_EXPIRED RESEARCH_SIGNAL_CANDIDATE"
    ).split()
)


def compare(seed=247, tapes=72, bars=70, compiled=None, *, end_digest=False):
    rng = Random(seed)  # noqa: S311 - reproducible synthetic candles
    counts = Counter()
    trail = hashlib.sha256()
    origin = datetime(2026, 3, 2, tzinfo=UTC)
    for i in range(tapes):
        variant = "ABC"[i % 3]
        policy = StructurePolicy(
            RunPolicy(
                variant,
                2 + i % 2,
                Decimal("0.1"),
                rng.choice(["immediate_prev", "last_counted"]),
                bool(i % 2),
                rng.choice([None, 5]),
                Decimal("0.5") if variant == "C" else None,
                variant == "C" and bool(i % 2),
            ),
            ("G1", "G2", "G2b", "G3")[i % 4],
            ("ignore", "count_as_bos", "require_body_cross")[i // 4 % 3],
            ("wick", "close", "touch")[i // 12 % 3],
            rng.choice([None, 2, 4]),
            rng.choice([None, Decimal(1)]),
            rng.choice([None, Decimal(6)]),
        )
        history = PriorRange(origin, 119, 81)
        slow = engine = fast = StructureState()
        for j in range(1, bars + 1):
            t = origin + timedelta(minutes=j)
            a, b, c, d = (rng.randint(80, 120) for _ in range(4))
            bar = BarClosed(
                EventTimes(t, t, t),
                t - timedelta(minutes=1),
                a,
                max(a, b, c, d),
                min(a, b, c, d),
                b,
            )
            params = {"atr_ticks": rng.choice([None, Decimal(7)]), "prior_range": history}
            slow, events = reference(slow, bar, policy, **params)
            engine, actual = step_structure(engine, bar, policy, **params)
            # For large pure-vs-reference campaigns compare every dataclass field
            # and event (including prior_state_hash), sealing the final state per tape.
            if slow != engine or events != actual:
                raise AssertionError((seed, i, j, events, actual, slow, engine))
            counts.update(e.kind for e in actual)
            if end_digest and not compiled and j != bars:
                continue
            canonical = wire(asdict(engine))
            if encode(slow) != canonical:
                raise AssertionError((seed, i, j, events, actual, slow, engine))
            if compiled:
                fast, out = step_structure(fast, bar, policy, kernel=compiled, **params)
                if wire(asdict(fast)) != canonical or out != actual:
                    raise AssertionError(("compiled boundary", seed, i, j))
            trail.update(hashlib.sha256(canonical).digest())
    return dict(
        seed=seed,
        provenance="SYNTHETIC",
        bars=tapes * bars,
        events=counts,
        state_chain=trail.hexdigest(),
        compiled_scope="boundary" if compiled else None,
        missing=sorted(KINDS - set(counts)),
    )


if __name__ == "__main__":
    from tools.benchmark_structure import compiled_flags

    print(json.dumps(compare(compiled=compiled_flags), indent=2))

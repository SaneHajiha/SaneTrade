"""Run ADR-024 with synthetic data. Preserve preregistration before drawing any tape."""

import hashlib
import json
import os
import subprocess
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from itertools import product
from pathlib import Path
from random import Random
from statistics import stdev

from packages.strategy_core.backtest import ResearchAccount, SimulatedVenue, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.inference import cscv_pbo, deflated_sharpe, sharpe_evidence
from packages.strategy_core.null_benchmark import _binomial_threshold, _wilson
from packages.strategy_core.replay_benchmarks import BASELINES
from packages.strategy_core.signals import Signal
from tools.run_baseline_replay import experiment


def family(seed, experiments, paths, horizon):
    ratios = ((1, 2), (2, 2), (2, 1))
    if min(experiments, paths, horizon) < 1 or experiments * paths * horizon > 100_000_000:
        raise ValueError("Invalid budget")
    rng = Random(seed)  # noqa: S311 - preregistered simulation
    thresholds = [_binomial_threshold(paths, a / (a + b), 0.05 / len(ratios)) for a, b in ratios]
    positives = censored = 0
    for _ in range(experiments):
        counts = [0] * len(ratios)
        for _ in range(paths):
            pending = set(range(len(ratios)))
            walk = 0
            for _ in range(horizon):
                walk += 1 if rng.getrandbits(1) else -1
                for i in tuple(pending):
                    stop, target = ratios[i]
                    if walk in (-stop, target):
                        counts[i] += int(walk == target)
                        pending.remove(i)
                if not pending:
                    break
            censored += len(pending)
        positives += any(x >= y for x, y in zip(counts, thresholds, strict=True))
    interval = _wilson(positives, experiments, 0.95) if not censored else None
    return dict(
        experiments=experiments,
        paths=paths,
        horizon=horizon,
        seed=seed,
        thresholds=thresholds,
        censored=censored,
        rate=None if censored else positives / experiments,
        wilson95=interval,
        upper_within_synthetic_limit=interval[1] <= 0.05 if interval else None,
        decision="NO_CANDIDATE",
    )


def latency(
    *,
    delays=(0, 1, 2, 4),
    windows=(1, 3),
    path=((0, 100), (1, 104), (2, 101), (3, 95), (4, 160), (5, 50)),
):
    """Explicit second offsets. The default experiment stays pinned to ADR-024."""
    if not path or max(windows) > path[-1][0]:
        raise ValueError("Missing quote horizon for expiry")

    now = datetime(2026, 3, 16, tzinfo=UTC)
    for side, delay, ttl, spread, margin, cap in product(
        ("LONG", "SHORT"), delays, windows, (2, 15, 25), (0, 100), (3, 50)
    ):
        quotes = tuple(
            ObservedQuote(now + timedelta(seconds=i), bid, bid + spread) for i, bid in path
        )
        signal = Signal("test", now, side, 1, "trend", D(100), D(120))
        venue = SimulatedVenue(D(".01"), D(10), D(".01"), D(100), D(margin), 1)
        trades = tick_backtest(
            (signal,),
            quotes,
            scenario=Scenario(
                "base", D(1), 1, 1, D(3), D(3), timedelta(seconds=delay), timedelta(seconds=ttl)
            ),
            account=ResearchAccount(D("0.01"), D(1), D(".01"), D(".20"), D(cap), venue),
            pip_size=D(".01"),
            entry_atr_ticks={"test": D(10)},
            atr_reward_multiple=D(2),
            rollovers=(),
        )
        for trade in trades:
            yield dict(
                side=side,
                delay=delay,
                window=ttl,
                spread=spread,
                margin=margin,
                cap=cap,
                portfolio=trade.portfolio,
                outcome=trade.rejection or trade.reason,
                filled=trade.fill_ticks,
                cost=trade.total_cost_cash,
                net_r=trade.net_r,
            )


def statistics(rows):
    rows = tuple(tuple(row) for row in rows)
    if any(v is None for r in rows for v in r):
        return {"dsr": None, "pbo": None, "reason": "UNSETTLED"}
    estimates = [sharpe_evidence(row) for row in rows]
    if None in estimates:
        return {"dsr": None, "pbo": None, "reason": "CONSTANT_OR_MISSING"}
    sd = stdev(item.sharpe for item in estimates)
    return dict(
        dsr=[
            asdict(
                deflated_sharpe(
                    item, effective_n=item.samples, independent_trials=len(rows), null_sharpe_sd=sd
                )
            )
            for item in estimates
        ],
        pbo=asdict(cscv_pbo(rows, blocks=8)),
        scope="exploratory_synthetic_only",
    )


def run(folder):
    folder.mkdir(exist_ok=False)
    digest = "0" * 64
    with (folder / "ledger.jsonl").open("x", encoding="utf-8") as file:

        def record(**data):
            nonlocal digest
            line = json.dumps(dict(previous=digest, **data), sort_keys=True, default=str)
            file.write(line + "\n")
            file.flush()
            os.fsync(file.fileno())
            digest = hashlib.sha256(line.encode()).hexdigest()

        record(
            provenance="SYNTHETIC",
            models=BASELINES,
            seed=247,
            blocks=8,
            observations=32,
            code=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            policy=hashlib.sha256(Path("docs/adr/ADR-024.md").read_bytes()).hexdigest(),
        )
        rows = {name: [] for name in BASELINES}
        for seed in range(247, 279):
            results = experiment(seed, 1)["baseline_summaries"]
            for name in BASELINES:
                value = results[name]["net_r"]
                record(seed=seed, model=name, summary=results[name])
                rows[name].append(float(value) if value is not None else None)
    tests = list(latency())
    report = dict(
        provenance="SYNTHETIC",
        family=family(247, 2000, 48, 256),
        outcomes=Counter(row["outcome"] for row in tests),
        selection=statistics(rows.values()),
        trial_models=list(rows),
        ledger_tail=digest,
        decision="NO_CANDIDATE",
    )
    for name, payload in (
        ("stats", report),
        ("sensitivity", dict(provenance="SYNTHETIC", cases=tests)),
    ):
        (folder / f"{name}.json").write_text(
            json.dumps(payload, indent=2, default=str), encoding="utf-8"
        )


if __name__ == "__main__":
    import sys

    run(Path(sys.argv[1]))

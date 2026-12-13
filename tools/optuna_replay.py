"""Use the workspace replay as the objective of a bounded, isolated Optuna pilot."""

import argparse
import hashlib
import json
import os
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from packages.strategy_core.synthetic_workspace import simulate
from tools.optuna_research import Plan, run_section


def workspace_objective(values: tuple[float, ...], sample: tuple[float, ...]) -> float:
    (candidate,) = values
    returns = [
        simulate(int(seed), int(candidate), spread_ticks=2, fee_minor=1, atr_ticks=4)[1].net_r
        for seed in sample
    ]
    if any(value is None for value in returns):
        raise ValueError("A synthetic position remained unresolved")
    return sum(float(value) for value in returns if value is not None) / len(sample)


def pilot(seed: int) -> dict[str, object]:
    url = make_url(os.environ["SANETRADE_TEST_DATABASE_URL"])
    if url.get_backend_name() != "postgresql" or url.host not in ("127.0.0.1", "localhost"):
        raise ValueError("Use a disposable local PostgreSQL test instance")
    schema = f"synthetic_optuna_replay_{uuid4().hex}"
    engine = create_engine(url, hide_parameters=True)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped = url.update_query_dict({"options": f"-csearch_path={schema}"})
    dsn = scoped.render_as_string(hide_password=False)
    synthetic_training = (float(seed), float(seed + 1), float(seed + 2))
    candidates = tuple((float(candidate),) for candidate in range(0, 1000, 10))
    source = hashlib.sha256(json.dumps(synthetic_training).encode()).hexdigest()
    fingerprint = hashlib.sha256()
    for path in (
        __file__,
        "packages/strategy_core/backtest.py",
        "packages/strategy_core/costs.py",
        "packages/strategy_core/signals.py",
        "packages/strategy_core/synthetic_workspace.py",
    ):
        fingerprint.update(Path(path).read_bytes())
    study = Plan(
        "synthetic-workspace-pilot", "train", source, fingerprint.hexdigest(), seed, candidates, 100
    )
    try:
        partial = run_section(
            dsn,
            study,
            synthetic_training,
            workspace_objective,
            budget=14,
            workers=2,
            max_seconds=90,
        )
        full = run_section(
            dsn,
            study,
            synthetic_training,
            workspace_objective,
            budget=100,
            workers=2,
            max_seconds=90,
        )
        repro = run_section(
            dsn,
            replace(study, study_name="synthetic-reproduction"),
            synthetic_training,
            workspace_objective,
            budget=100,
            workers=1,
            max_seconds=90,
        )
        if (
            partial.completed != 14
            or partial.pilot_complete
            or not full.pilot_complete
            or full.completed != 100
            or full.scores_sha256 != repro.scores_sha256
        ):
            raise RuntimeError("Replay optimization did not recover and reproduce the pilot")
        return {
            "provenance": "SYNTHETIC",
            "source_sha256": source,
            "evaluator_sha256": study.evaluator_sha256,
            "initial": asdict(partial),
            "resumed": asdict(full),
            "reproduced_scores_sha256": repro.scores_sha256,
            "candidate_selection": "NO_CANDIDATE",
        }
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    arguments.output.write_text(
        json.dumps(pilot(arguments.seed), indent=2) + "\n", encoding="utf-8"
    )

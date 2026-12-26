"""Verify optional research libraries using an explicitly disposable PostgreSQL schema."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from uuid import uuid4

import numpy as np
from arch.bootstrap import MCS, SPA, StepM, optimal_block_length
from skfolio.model_selection import CombinatorialPurgedCV
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from packages.strategy_core.inference import deflated_sharpe, sharpe_evidence
from packages.strategy_core.probability import OutcomeLabel
from packages.strategy_core.research_sampling import Label, combinatorial_purged
from tools.calibration_research import Example, evaluate_synthetic
from tools.optuna_research import Plan, run_section


def objective(row: tuple[float, ...], sample: tuple[float, ...]) -> float:
    return -sum((value - row[0]) ** 2 for value in sample)


def screening(row: tuple[float, ...], sample: tuple[float, ...]) -> float:
    return -abs(row[0] - sample[0])


def compare_cpcv() -> int:
    start = datetime(2026, 3, 16, tzinfo=UTC)
    labels = tuple(
        Label(start + timedelta(days=index), start + timedelta(days=index + 2))
        for index in range(35)
    )
    reference = CombinatorialPurgedCV(n_folds=4, n_test_folds=2, purged_size=2, embargo_size=1)
    external = {
        (tuple(int(i) for i in train), tuple(sorted(int(i) for group in tests for i in group)))
        for train, tests in reference.split(np.zeros((len(labels), 1)))
    }
    actual = combinatorial_purged(labels, groups=4, test_groups=2, embargo=timedelta(days=1))
    ours = {(fold.train, fold.test) for fold in actual}
    if ours != external:
        raise ValueError(f"CPCV differs from independent reference ({len(ours ^ external)} pairs)")
    return len(actual)


def synthetic_inference() -> dict[str, object]:
    random = np.random.default_rng(247)
    n = 160
    benchmark = np.zeros(n)
    # Positive expected model loss represents a no-edge challenger ensemble.
    competitors = random.normal(0.15, 1, (n, 1000))
    estimated = float(optimal_block_length(competitors[:, 0]).iloc[0]["stationary"])
    block_size = max(1, round(estimated))
    spa = SPA(benchmark, competitors, block_size=block_size, reps=499, seed=247)
    spa.compute()
    values = {str(name): float(value) for name, value in spa.pvalues.items()}
    step = StepM(benchmark, competitors[:, :12], block_size=block_size, reps=499, seed=247)
    step.compute()
    mcs = MCS(
        np.column_stack((benchmark, competitors[:, :12] + 1)),
        size=0.05,
        reps=499,
        block_size=block_size,
        seed=247,
    )
    mcs.compute()
    noise = [sharpe_evidence(tuple(row)) for row in random.normal(0, 1, (1000, n))]
    strongest = max((item for item in noise if item), key=lambda item: item.sharpe)
    dispersion = float(np.std([item.sharpe for item in noise if item], ddof=1))
    dsr = deflated_sharpe(
        strongest, effective_n=n, independent_trials=1000, null_sharpe_sd=dispersion
    )
    if values["consistent"] < 0.05 or step.superior_models or list(mcs.included) != [0]:
        raise ValueError("Synthetic negative control failed SPA")
    if dsr.probability is None or dsr.probability >= 0.95:
        raise ValueError("Strongest synthetic noise challenger incorrectly cleared DSR")
    return {
        "noise_candidates": 1000,
        "observations": n,
        "bootstrap_reps": 499,
        "stationary_estimated_block": estimated,
        "stationary_block_used": block_size,
        "spa": values,
        "stepm_superior": list(step.superior_models),
        "mcs_included": [int(item) for item in mcs.included],
        "dsr_strongest_noise_trial": dsr.probability,
    }


def verify_optuna() -> dict[str, object]:
    url = make_url(os.environ["SANETRADE_TEST_DATABASE_URL"])
    if url.get_backend_name() != "postgresql" or url.host not in ("127.0.0.1", "localhost"):
        raise ValueError("Use the disposable local PostgreSQL test instance")
    schema = f"sanetrade_optuna_{uuid4().hex}"
    engine = create_engine(url, hide_parameters=True)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped = url.update_query_dict({"options": f"-csearch_path={schema}"})
    dsn = scoped.render_as_string(hide_password=False)
    try:
        plan = Plan(
            "synthetic-parallel-resume",
            "validation",
            "a" * 64,
            "b" * 64,
            247,
            tuple((float(index),) for index in range(12)),
            4,
        )
        sample = (5.0, 5.0, 5.0)
        part = run_section(dsn, plan, sample, objective, budget=2, workers=2, max_seconds=30)
        if part.completed != 2 or part.pilot_complete:
            raise ValueError("Expected incomplete pilot checkpoint")
        try:
            run_section(
                dsn,
                plan,
                sample,
                objective,
                budget=1,
                workers=1,
                max_seconds=30,
                expand_after_pilot=True,
            )
        except RuntimeError as err:
            if "completed pilot" not in str(err):
                raise
        else:
            raise ValueError("Expansion proceeded before the pilot completed")
        pilot = run_section(dsn, plan, sample, objective, budget=8, workers=2, max_seconds=30)
        full = run_section(
            dsn,
            plan,
            sample,
            objective,
            budget=8,
            workers=2,
            max_seconds=30,
            expand_after_pilot=True,
        )
        if (pilot.completed, full.completed, full.best) != (4, 12, 0.0):
            raise ValueError("Unexpected synthetic pilot/resume result")
        # A separate study and worker count must reproduce every candidate score.
        single = replace(plan, study_name="synthetic-reproduction")
        run_section(dsn, single, sample, objective, budget=4, workers=1, max_seconds=45)
        repeat = run_section(
            dsn,
            single,
            sample,
            objective,
            budget=12,
            workers=1,
            max_seconds=45,
            expand_after_pilot=True,
        )
        if repeat.scores_sha256 != full.scores_sha256:
            raise ValueError("Separate steady-seed study changed candidate scores")
        larger_pilot = verify_pilot(dsn)
        return {
            "pilot": pilot.completed,
            "completed": full.completed,
            "best": full.best,
            "reproducible_scores_sha256": full.scores_sha256,
            "screened_scaling_pilot": larger_pilot,
        }
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


def verify_pilot(dsn: str) -> dict[str, object]:
    candidates = tuple((index / 10.0,) for index in range(100))
    plan = Plan(
        "synthetic-screened-100",
        "train",
        "c" * 64,
        "d" * 64,
        414,
        candidates,
        100,
        "e" * 64,
        -2.0,
    )
    starts = 0

    def cancel() -> bool:
        nonlocal starts
        starts += 1
        return starts >= 2

    sample = (5.0, 5.0, 5.0)
    options = dict(budget=100, workers=4, max_seconds=120, screen=screening)
    partial = run_section(dsn, plan, sample, objective, cancel=cancel, **options)
    if not partial.cancelled or not partial.completed + partial.pruned == 4:
        raise ValueError("Cancellation lost the completed batch")
    resumed = run_section(dsn, plan, sample, objective, **options)
    audit = run_section(dsn, plan, sample, objective, **options)
    if (
        not resumed.pilot_complete
        or resumed.completed != 41
        or resumed.pruned != 59
        or resumed.best != 0.0
        or resumed != audit
    ):
        raise ValueError("Pilot pruning or idempotent restart failed")
    return {
        "candidates": len(candidates),
        "workers": 4,
        "settled_before_cancel": partial.completed + partial.pruned,
        "computed": resumed.completed,
        "pruned": resumed.pruned,
        "idempotent_resume": resumed == audit,
    }


def verify_calibration() -> dict[str, object]:
    random = np.random.default_rng(814)
    start = datetime(2026, 3, 16, tzinfo=UTC)
    rows = []
    classes = ("TP_FIRST", "SL_FIRST", "OTHER_EXIT", "TIMEOUT", "UNFILLED")
    for i in range(3000):
        x = i % 2
        probabilities = (0.50, 0.1, 0.1, 0.1, 0.2) if x else (0.10, 0.35, 0.1, 0.1, 0.35)
        outcome = classes[int(random.choice(5, p=probabilities))]
        date = start + timedelta(minutes=4 * i)
        rows.append(
            Example(
                date,
                date,
                OutcomeLabel(outcome, date + timedelta(minutes=1), outcome != "UNFILLED"),
                (float(x),),
            )
        )
    train, tuning, evaluation = tuple(rows[:1200]), tuple(rows[1200:2200]), tuple(rows[2200:])
    config = dict(minimum=100, alpha=0.1, seed=814)
    result = evaluate_synthetic(train, tuning, evaluation, **config)
    if evaluate_synthetic(train[:5], tuning, evaluation, **config)["models"] is not None:
        raise ValueError("Insufficient calibration data did not abstain")
    try:
        evaluate_synthetic(train, tuning, tuple(rows[2100:]), **config)
    except ValueError as exc:
        if "Overlapping" not in str(exc):
            raise
    else:
        raise ValueError("The chronological partition accepted overlapping observations")
    models = result["models"]
    if (
        not isinstance(models, dict)
        or len(models) != 4
        or any(
            row["brier"] >= row["training_base_brier"]
            or row["log_loss"] >= row["training_base_log_loss"]
            or row["conformal_empirical_coverage"] < 0.86
            for row in models.values()
        )
    ):
        raise ValueError("Synthetic calibration pilot failed")
    return result


if __name__ == "__main__":
    print(
        json.dumps(
            {
                "provenance": "SYNTHETIC",
                "libraries": {
                    name: version(name) for name in ("optuna", "skfolio", "arch", "lightgbm")
                },
                "cpcv_matching_splits": compare_cpcv(),
                "statistical_negative_controls": synthetic_inference(),
                "postgres_optuna": verify_optuna(),
                "calibration": verify_calibration(),
            },
            indent=2,
        )
    )

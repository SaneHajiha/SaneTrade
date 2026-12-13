"""Chronological synthetic calibration pilot for probabilistic research."""

import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss

from packages.data.timebase import utc
from packages.strategy_core.probability import OutcomeLabel

FILLED = ("TP_FIRST", "SL_FIRST", "OTHER_EXIT", "TIMEOUT")


@dataclass(frozen=True)
class Example:
    observed_at: datetime
    available_at: datetime
    label: OutcomeLabel
    features: tuple[float, ...]


def _partition(rows: tuple[Example, ...]) -> tuple[np.ndarray, np.ndarray]:
    if any(
        not utc(row.available_at) <= utc(row.observed_at) < utc(row.label.available_at)
        or row.label.filled != (row.label.outcome != "UNFILLED")
        for row in rows
    ):
        raise ValueError("Feature availability overlaps the target label")
    values = np.asarray([row.features for row in rows], dtype=float)
    if values.ndim != 2 or not values.shape[1] or not np.isfinite(values).all():
        raise ValueError("Each observation requires the same finite feature vector")
    return values, np.asarray([row.label.outcome for row in rows])


def _conformal(
    probabilities: np.ndarray, labels: np.ndarray, classes: np.ndarray, alpha: float
) -> float:
    n = len(labels)
    rank = math.ceil((n + 1) * (1 - alpha))
    if rank > n:
        return 1.0
    matches = labels[:, None] == classes[None, :]
    scores = 1 - probabilities[matches]
    return float(np.sort(scores)[rank - 1])


def evaluate_synthetic(
    train: tuple[Example, ...],
    tuning: tuple[Example, ...],
    evaluation: tuple[Example, ...],
    *,
    minimum: int,
    alpha: float,
    seed: int,
) -> dict[str, object]:
    """Audit disjoint synthetic partitions; evaluation never fits or calibrates."""
    split = len(tuning) // 2
    partitions = (train, tuning[:split], tuning[split:], evaluation)
    if minimum < 10 or not 0 < alpha < 1:
        raise ValueError("The diagnostic requires explicit sample and error budgets")
    if min(map(len, partitions)) < minimum:
        return {"provenance": "SYNTHETIC", "models": None, "reason": "INSUFFICIENT_SAMPLE"}
    for before, after in zip(partitions, partitions[1:], strict=False):
        if max(utc(row.label.available_at) for row in before) >= min(
            utc(row.observed_at) for row in after
        ):
            raise ValueError("Overlapping train/calibration/evaluation windows")
    (x, y), (cx, cy), (qx, qy), (ex, ey) = map(_partition, partitions)
    required = set(FILLED) | {"UNFILLED"}
    for labels in (y, cy, qy, ey):
        if not required <= set(labels):
            return {"provenance": "SYNTHETIC", "models": None, "reason": "MISSING_OUTCOME_CLASS"}

    matrices = (
        ("filled_outcome", *(labels != "UNFILLED" for labels in (y, cy, qy, ey))),
        ("fill", *(np.ones(len(labels), bool) for labels in (y, cy, qy, ey))),
    )
    output: dict[str, object] = {}
    columns = [f"feature_{i}" for i in range(x.shape[1])]
    if any(values.shape[1] != len(columns) for values in (cx, qx, ex)):
        raise ValueError("The feature shape changed across partitions")
    for scope, tm, cm, qm, em in matrices:
        target = (y[tm] != "UNFILLED") if scope == "fill" else y[tm]
        cal = (cy[cm] != "UNFILLED") if scope == "fill" else cy[cm]
        test = (ey[em] != "UNFILLED") if scope == "fill" else ey[em]
        quantile = (qy[qm] != "UNFILLED") if scope == "fill" else qy[qm]
        classifiers = {
            "logistic": LogisticRegression(max_iter=1000, random_state=seed),
            "lightgbm": LGBMClassifier(
                random_state=seed,
                n_jobs=1,
                n_estimators=48,
                num_leaves=7,
                deterministic=True,
                force_col_wise=True,
                verbosity=-1,
            ),
        }
        for name, model in classifiers.items():
            model.fit(pd.DataFrame(x[tm], columns=columns), target)
            classes = model.classes_
            raw = model.predict_proba(pd.DataFrame(cx[cm], columns=columns))
            # Only the chronological calibration set learns the recalibration map.
            calibrator = LogisticRegression(max_iter=1000, random_state=seed)
            calibrator.fit(np.log(np.clip(raw, 1e-12, 1)), cal)
            held_calibration = calibrator.predict_proba(
                np.log(
                    np.clip(model.predict_proba(pd.DataFrame(qx[qm], columns=columns)), 1e-12, 1)
                )
            )
            threshold = _conformal(held_calibration, quantile, classes, alpha)
            predictions = calibrator.predict_proba(
                np.log(
                    np.clip(model.predict_proba(pd.DataFrame(ex[em], columns=columns)), 1e-12, 1)
                )
            )
            sets = (1 - predictions) <= threshold
            actual = test[:, None] == classes[None, :]
            rates = np.mean(target[:, None] == classes[None, :], axis=0)
            baseline = np.broadcast_to(rates, predictions.shape)
            output[f"{scope}/{name}"] = {
                "observations": len(test),
                "brier": float(np.mean(np.sum((predictions - actual) ** 2, axis=1))),
                "training_base_brier": float(np.mean(np.sum((baseline - actual) ** 2, axis=1))),
                "log_loss": float(log_loss(test, predictions, labels=classes)),
                "training_base_log_loss": float(log_loss(test, baseline, labels=classes)),
                "conformal_empirical_coverage": float(np.mean(np.any(sets & actual, axis=1))),
                "conformal_abstentions": int(np.sum(np.sum(sets, axis=1) != 1)),
            }
    return {"provenance": "SYNTHETIC", "models": output, "reason": None}

"""Causal multi-outcome labels and calibration evidence for research."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from statistics import NormalDist, fmean
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.backtest import ReplayTrade

type Outcome = Literal["TP_FIRST", "SL_FIRST", "OTHER_EXIT", "TIMEOUT", "UNFILLED"]


@dataclass(frozen=True)
class OutcomeLabel:
    outcome: Outcome
    available_at: datetime
    filled: bool


def outcome_label(
    trade: ReplayTrade,
    *,
    decided_at: datetime,
    coverage_through: datetime,
    horizon: datetime,
    as_of: datetime,
) -> OutcomeLabel | None:
    decided, covered, end, cutoff = map(utc, (decided_at, coverage_through, horizon, as_of))
    if end <= decided:
        raise ValueError("The label horizon must be after the decision")
    observable = min(covered, cutoff)
    if trade.reason in ("AMBIGUOUS", "BUSY"):
        return None
    entry = utc(trade.entry_at) if trade.entry_at is not None else None
    exit_time = utc(trade.exit_at) if trade.exit_at is not None else None
    if (entry is not None and entry < decided) or (
        exit_time is not None and (entry is None or exit_time < entry)
    ):
        raise ValueError("Invalid observed entry/exit chronology")
    if trade.reason in ("TARGET", "STOP", "OTHER_EXIT") and exit_time is None:
        raise ValueError("An observed close reason requires its availability time")
    if exit_time is not None and exit_time <= min(observable, end):
        outcome: Outcome = (
            "TP_FIRST"
            if trade.reason == "TARGET"
            else "SL_FIRST"
            if trade.reason == "STOP"
            else "OTHER_EXIT"
        )
        return OutcomeLabel(outcome, exit_time, True)
    if observable < end:
        return None
    if entry is not None and entry <= end:
        return OutcomeLabel("TIMEOUT", end, True)
    return OutcomeLabel("UNFILLED", end, False)


@dataclass(frozen=True)
class Frequency:
    estimate: float
    lower: float
    upper: float
    count: int


def historical_frequency(
    labels: Sequence[OutcomeLabel], *, target: Outcome, as_of: datetime, minimum: int, level: float
) -> Frequency | None:
    if target == "UNFILLED" or minimum < 1 or not 0 < level < 1:
        raise ValueError("Provide a filled-event outcome and an explicit interval policy")
    cutoff = utc(as_of)
    observed = [label for label in labels if label.filled and label.available_at <= cutoff]
    n = len(observed)
    if n < minimum:
        return None
    p = sum(label.outcome == target for label in observed) / n
    z = NormalDist().inv_cdf((1 + level) / 2)
    denominator = 1 + z**2 / n
    center = (p + z**2 / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denominator
    return Frequency(p, max(0, center - margin), min(1, center + margin), n)


@dataclass(frozen=True)
class Calibration:
    brier: float
    log_loss: float
    baseline_brier: float
    baseline_log_loss: float
    reliability: tuple[tuple[int, float, float], ...]


def calibration(
    pairs: Sequence[tuple[float, bool]], *, training_base_rate: float, bins: int, minimum: int
) -> Calibration | None:
    """Score observations against a frozen training-only baseline."""
    if not 0 < training_base_rate < 1 or not 2 <= bins <= 20 or minimum < 1:
        raise ValueError("Invalid predeclared calibration inputs")
    if any(not 0 <= predicted <= 1 for predicted, _ in pairs):
        raise ValueError("Invalid probability")
    if len(pairs) < minimum:
        return None
    grouped: list[list[tuple[float, bool]]] = [[] for _ in range(bins)]
    for prediction, observed in pairs:
        grouped[min(bins - 1, int(prediction * bins))].append((prediction, observed))

    def loss(p: float, event: bool) -> float:
        return -math.log(max(1e-15, p if event else 1 - p))

    return Calibration(
        fmean((p - y) ** 2 for p, y in pairs),
        fmean(loss(p, y) for p, y in pairs),
        fmean((training_base_rate - y) ** 2 for _, y in pairs),
        fmean(loss(training_base_rate, y) for _, y in pairs),
        tuple(
            (len(group), fmean(p for p, _ in group), fmean(y for _, y in group))
            for group in grouped
            if group
        ),
    )

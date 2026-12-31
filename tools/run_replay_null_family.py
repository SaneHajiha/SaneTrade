"""Bounded negative controls for the research replay, never a strategy promotion test."""

import argparse
import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

from packages.strategy_core.baseline_contest import experiment
from packages.strategy_core.null_benchmark import _wilson
from packages.strategy_core.replay_benchmarks import BASELINES


@dataclass(frozen=True)
class ReplayNullStudy:
    provenance: Literal["SYNTHETIC"]
    scope: Literal["COMMON_FIXED_EXITS_AND_SYNTHETIC_COSTS"]
    seed: int
    families: int
    draws_per_strategy: int
    alpha: Decimal
    confidence: float
    family_rejections: int
    family_indeterminate: int
    false_positive_rate: float | None
    wilson_interval: tuple[float, float] | None
    unresolved_rate_bounds: tuple[float, float]
    promotion: Literal["NO_CANDIDATE"]


def _family_state(tails: object, alpha: Decimal) -> bool | None:
    if not isinstance(tails, dict) or set(tails) != set(BASELINES):
        raise ValueError("Unexpected baseline family")
    adjusted = [tails[name] for name in BASELINES]
    if any(p is not None and (not isinstance(p, Decimal) or not 0 <= p <= 1) for p in adjusted):
        raise ValueError("Invalid adjusted tail")
    if any(p is not None and p <= alpha for p in adjusted):
        return True
    if all(p is not None for p in adjusted):
        return False
    return None


def replay_null_study(
    *, seed: int, families: int, draws: int, alpha: Decimal, confidence: float
) -> ReplayNullStudy:
    if (
        not alpha.is_finite()
        or not 0 < alpha < 1
        or not 0 < confidence < 1
        or not 1 <= families <= 1024
        or not 1 <= draws <= 2000
        or families * draws * len(BASELINES) > 250_000
    ):
        raise ValueError("Invalid or unbounded replay null study")
    if alpha * (draws + 1) < len(BASELINES):
        raise ValueError("Insufficient draw resolution for the declared Holm family and alpha")

    states = [
        _family_state(
            experiment(seed + index, draws)["synthetic_holm_adjusted_tails"],
            alpha,
        )
        for index in range(families)
    ]
    rejected, indeterminate = states.count(True), states.count(None)
    low, high = rejected / families, (rejected + indeterminate) / families
    return ReplayNullStudy(
        provenance="SYNTHETIC",
        scope="COMMON_FIXED_EXITS_AND_SYNTHETIC_COSTS",
        seed=seed,
        families=families,
        draws_per_strategy=draws,
        alpha=alpha,
        confidence=confidence,
        family_rejections=rejected,
        family_indeterminate=indeterminate,
        false_positive_rate=None if indeterminate else low,
        wilson_interval=None if indeterminate else _wilson(rejected, families, confidence),
        unresolved_rate_bounds=(low, high),
        promotion="NO_CANDIDATE",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Synthetic family-wise accounting via costed replay"
    )
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--families", type=int, required=True)
    parser.add_argument("--draws", type=int, required=True)
    parser.add_argument("--alpha", type=Decimal, required=True)
    parser.add_argument("--confidence", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = replay_null_study(
        seed=args.seed,
        families=args.families,
        draws=args.draws,
        alpha=args.alpha,
        confidence=args.confidence,
    )
    args.output.write_text(
        json.dumps(asdict(result), default=str, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()

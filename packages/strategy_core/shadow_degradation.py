"""Read-only degradation monitor for aligned, frozen research return tracks."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise

from packages.data.timebase import utc
from packages.strategy_core.inference import probabilistic_sharpe, sharpe_evidence


@dataclass(frozen=True)
class ShadowReturn:
    available_at: datetime
    champion: float
    challenger: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "available_at", utc(self.available_at))
        if not (math.isfinite(self.champion) and math.isfinite(self.challenger)):
            raise ValueError("Both aligned returns must be finite")


@dataclass(frozen=True)
class ShadowPolicy:
    champion_version: str
    challenger_version: str
    reference_return: float
    allowance: float
    cusum_threshold: float
    psr_window: int
    benchmark_sharpe: float
    effective_n: float
    psr_floor: float

    def __post_init__(self) -> None:
        if (
            not self.champion_version
            or not self.challenger_version
            or self.champion_version == self.challenger_version
            or not all(
                math.isfinite(v)
                for v in (
                    self.reference_return,
                    self.allowance,
                    self.cusum_threshold,
                    self.benchmark_sharpe,
                    self.effective_n,
                    self.psr_floor,
                )
            )
            or self.allowance < 0
            or self.cusum_threshold <= 0
            or self.psr_window < 3
            or not 1 < self.effective_n <= self.psr_window
            or not 0 < self.psr_floor < 1
        ):
            raise ValueError("Explicit frozen versions and degradation thresholds are required")


@dataclass(frozen=True)
class ShadowReading:
    available_at: datetime
    champion_version: str
    challenger_version: str
    champion_downside_cusum: float
    champion_psr: float | None
    challenger_psr: float | None
    alert: bool


def shadow_degradation(
    rows: Sequence[ShadowReturn], policy: ShadowPolicy
) -> tuple[ShadowReading, ...]:
    """Alert while leaving the active and shadow versions unchanged."""
    if any(left.available_at >= right.available_at for left, right in pairwise(rows)):
        raise ValueError("Keep aligned returns in strictly increasing order")
    results = []
    downside = 0.0
    for i, row in enumerate(rows):
        downside = max(0.0, downside + policy.reference_return - row.champion - policy.allowance)
        champion_psr = challenger_psr = None
        if i + 1 >= policy.psr_window:
            window = rows[i + 1 - policy.psr_window : i + 1]
            champion = sharpe_evidence([sample.champion for sample in window])
            challenger = sharpe_evidence([sample.challenger for sample in window])
            if champion is not None:
                champion_psr = probabilistic_sharpe(
                    champion, policy.benchmark_sharpe, effective_n=policy.effective_n
                )
            if challenger is not None:
                challenger_psr = probabilistic_sharpe(
                    challenger, policy.benchmark_sharpe, effective_n=policy.effective_n
                )
        alert = downside >= policy.cusum_threshold or (
            champion_psr is not None and champion_psr < policy.psr_floor
        )
        results.append(
            ShadowReading(
                row.available_at,
                policy.champion_version,
                policy.challenger_version,
                downside,
                champion_psr,
                challenger_psr,
                alert,
            )
        )
    return tuple(results)

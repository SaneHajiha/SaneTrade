"""Prospective advisory experiment design. No model invocation or strategy inputs."""

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import datetime
from statistics import NormalDist
from typing import Literal

from packages.data.timebase import utc

type Arm = Literal["ADVISORY", "REFERENCE"]


@dataclass(frozen=True)
class ProspectivePlan:
    version_sha256: str
    allocation_seed: int
    registered_at: datetime
    first_observation: datetime
    minimum_per_arm: int

    def __post_init__(self) -> None:
        registered, first = utc(self.registered_at), utc(self.first_observation)
        if (
            not re.fullmatch(r"[a-f0-9]{64}", self.version_sha256)
            or not registered < first
            or self.minimum_per_arm < 1
        ):
            raise ValueError("An advisory study requires a frozen version and a prospective window")
        object.__setattr__(self, "registered_at", registered)
        object.__setattr__(self, "first_observation", first)

    def allocate(self, witness_id: str, available_at: datetime) -> Arm:
        if (
            not re.fullmatch(r"[a-f0-9]{64}", witness_id)
            or utc(available_at) < self.first_observation
        ):
            raise ValueError("Assignment requires a prospective content-addressed witness")
        identity = f"{self.version_sha256}/{self.allocation_seed}/{witness_id}"
        return "ADVISORY" if hashlib.sha256(identity.encode()).digest()[0] % 2 else "REFERENCE"


@dataclass(frozen=True)
class ProspectiveOutcome:
    witness_id: str
    version_sha256: str
    arm: Arm
    allocated_at: datetime
    assessed_at: datetime
    observed_success: bool


def review_counts(
    plan: ProspectivePlan, outcomes: tuple[ProspectiveOutcome, ...]
) -> dict[Arm, tuple[int, int]] | None:
    """Return successes and totals only after both arms reach the preregistered size."""
    counts: dict[Arm, tuple[int, int]] = {"ADVISORY": (0, 0), "REFERENCE": (0, 0)}
    used = set()
    for entry in outcomes:
        if (
            entry.witness_id in used
            or entry.version_sha256 != plan.version_sha256
            or entry.arm != plan.allocate(entry.witness_id, entry.allocated_at)
            or utc(entry.assessed_at) <= utc(entry.allocated_at)
        ):
            raise ValueError("Outcome does not match the preregistered assignment")
        used.add(entry.witness_id)
        positives, total = counts[entry.arm]
        counts[entry.arm] = positives + int(entry.observed_success), total + 1
    return counts if all(total >= plan.minimum_per_arm for _, total in counts.values()) else None


def approximate_arm_size(baseline: float, detectable: float, *, alpha: float, power: float) -> int:
    """Asymptotic equal-arm planning for independent binary observations."""
    if not (
        0 < baseline < 1
        and 0 < detectable < 1
        and baseline != detectable
        and 0 < alpha < 1
        and 0.5 < power < 1
    ):
        raise ValueError("Independent binary planning requires explicit valid assumptions")
    average = (baseline + detectable) / 2
    normal = NormalDist()
    null = normal.inv_cdf(1 - alpha / 2) * math.sqrt(2 * average * (1 - average))
    alternative = normal.inv_cdf(power) * math.sqrt(
        baseline * (1 - baseline) + detectable * (1 - detectable)
    )
    return math.ceil(((null + alternative) / (detectable - baseline)) ** 2)

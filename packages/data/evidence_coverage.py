"""Per-candidate evidence-tier accounting without inferring market-data authority."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from packages.data.lake import Provenance

type Tier = Literal["T0", "T1", "T2"]
type Bucket = Literal["T0", "T1", "T2", "SYNTHETIC", "MISSING"]
BUCKETS: tuple[Bucket, ...] = ("T0", "T1", "T2", "SYNTHETIC", "MISSING")


@dataclass(frozen=True)
class EvidenceOutcome:
    opportunity: str
    source: Provenance | None
    ambiguous: bool
    settled_r: Decimal | None

    def __post_init__(self) -> None:
        if not self.opportunity or (
            self.settled_r is not None and (self.source is None or not self.settled_r.is_finite())
        ):
            raise ValueError("Invalid candidate evidence outcome")

    @property
    def bucket(self) -> Bucket:
        if self.source is None:
            return "MISSING"
        return self.source.tier or "SYNTHETIC"


@dataclass(frozen=True)
class CoverageRow:
    tier: Bucket
    opportunities: int
    ambiguous: int
    share: Decimal | None
    settled: int
    total_r: Decimal | None


def evidence_coverage(outcomes: Iterable[EvidenceOutcome]) -> tuple[CoverageRow, ...]:
    """Account once per opportunity, keeping missing and synthetic rows visible."""
    grouped: dict[Bucket, list[EvidenceOutcome]] = {bucket: [] for bucket in BUCKETS}
    unique: set[str] = set()
    for outcome in outcomes:
        if outcome.opportunity in unique:
            raise ValueError("An opportunity needs one selected outcome tier")
        unique.add(outcome.opportunity)
        grouped[outcome.bucket].append(outcome)
    rows = []
    for tier, values in grouped.items():
        returns = [row.settled_r for row in values if row.settled_r is not None]
        rows.append(
            CoverageRow(
                tier,
                len(values),
                sum(row.ambiguous for row in values),
                Decimal(len(values)) / len(unique) if unique else None,
                len(returns),
                sum(returns, Decimal(0)) if returns else None,
            )
        )
    return tuple(rows)

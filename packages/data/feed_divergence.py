"""Compare normalized, available H4 closes without filling gaps across feeds."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from packages.data.timebase import EventTimes, utc


@dataclass(frozen=True)
class FeedClose:
    times: EventTimes
    close: Decimal

    def __post_init__(self) -> None:
        if not self.close.is_finite() or self.close <= 0:
            raise ValueError("H4 close must be a positive finite price")


@dataclass(frozen=True)
class CloseDivergence:
    closed_at: datetime
    available_at: datetime
    difference: Decimal
    alert: bool


@dataclass(frozen=True)
class FeedComparison:
    matches: tuple[CloseDivergence, ...]
    missing_broker: tuple[datetime, ...]
    missing_research: tuple[datetime, ...]


def compare_h4_closes(
    broker: Sequence[FeedClose],
    research: Sequence[FeedClose],
    *,
    as_of: datetime,
    threshold: Decimal,
) -> FeedComparison:
    """Compare final closes on exact shared UTC labels, with an exclusive threshold."""
    cutoff = utc(as_of)
    if not threshold.is_finite() or threshold < 0:
        raise ValueError("Divergence threshold must be a finite nonnegative price")

    def snapshot(rows: Sequence[FeedClose]) -> dict[datetime, FeedClose]:
        available: dict[datetime, FeedClose] = {}
        for row in rows:
            if row.times.available_at > cutoff:
                continue
            label = row.times.event_time
            if label in available:
                raise ValueError("Duplicate H4 close for one feed")
            available[label] = row
        return available

    native, secondary = snapshot(broker), snapshot(research)
    matches = []
    for label in sorted(native.keys() & secondary.keys()):
        left, right = native[label], secondary[label]
        difference = right.close - left.close
        matches.append(
            CloseDivergence(
                label,
                max(left.times.available_at, right.times.available_at),
                difference,
                abs(difference) > threshold,
            )
        )
    return FeedComparison(
        tuple(matches),
        tuple(sorted(secondary.keys() - native.keys())),
        tuple(sorted(native.keys() - secondary.keys())),
    )

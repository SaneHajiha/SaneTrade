"""Private fixture comparison on identical chart identities, without approving a baseline."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from services.api.owner_fixtures import ChartMark, Marker, OwnerFixture

type DeltaKind = Literal["MISSING_LABEL", "EXTRA_LABEL", "PRICE", "TIME", "TIME_AND_PRICE"]


@dataclass(frozen=True)
class EngineCandidateMarks:
    source_sha256: str
    timeframe: str
    time_basis: str
    input_offset_seconds: int
    from_time: int
    through_time: int
    dataset: str | None
    direction: str
    marks: tuple[ChartMark, ...]


@dataclass(frozen=True)
class MarkKey:
    label: Marker
    display_time: int
    price: Decimal


@dataclass(frozen=True)
class FixtureDelta:
    kind: DeltaKind
    owner: MarkKey | None
    engine: MarkKey | None


def compare_fixture(
    owner: OwnerFixture, candidate: EngineCandidateMarks
) -> tuple[FixtureDelta, ...]:
    """Cancel exact multiset matches, then compare unambiguous single-mark pairs."""
    if any(
        getattr(owner, field) != getattr(candidate, field)
        for field in (
            "source_sha256",
            "timeframe",
            "time_basis",
            "input_offset_seconds",
            "from_time",
            "through_time",
            "dataset",
            "direction",
        )
    ):
        raise ValueError("Chart identity mismatch; comparison is undefined")

    def index(values: tuple[ChartMark, ...]) -> Counter[MarkKey]:
        return Counter(MarkKey(mark.label, mark.display_time, mark.price) for mark in values)

    left, right = index(owner.marks), index(candidate.marks)
    missing, extra = left - right, right - left
    deltas = []
    for label in sorted({item.label for item in missing | extra}):
        expected = sorted(
            (item for item in missing.elements() if item.label == label),
            key=lambda item: (item.display_time, item.price),
        )
        actual = sorted(
            (item for item in extra.elements() if item.label == label),
            key=lambda item: (item.display_time, item.price),
        )
        if len(expected) == len(actual) == 1:
            a, b = expected[0], actual[0]
            kind: DeltaKind = (
                "PRICE"
                if a.display_time == b.display_time
                else ("TIME" if a.price == b.price else "TIME_AND_PRICE")
            )
            deltas.append(FixtureDelta(kind, a, b))
        else:
            deltas.extend(FixtureDelta("MISSING_LABEL", item, None) for item in expected)
            deltas.extend(FixtureDelta("EXTRA_LABEL", None, item) for item in actual)
    return tuple(deltas)

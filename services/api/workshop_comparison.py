"""Compare the H1 entry check on the owner's immutable replay prefix."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from packages.data.timebase import EventTimes
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.owner_research_signals import ClosedCandle, ObservedBreak
from services.api.blind_review import HOUR, ReviewCut
from services.api.blind_review_notes import LockedB, ReviewNotes, validate_notes
from services.api.owner_chart import Candle


class Comparison(BaseModel):
    sample: int
    status: Literal["MATCH", "DISAGREEMENT", "UNRESOLVED", "OWNER_NOT_REVIEWED", "REVIEW_ONLY"]
    owner_assessment: str | None = None
    first_engine_cross_label: int | None = None
    reason: str | None = None


def _ordinal_candle(row: Candle) -> ClosedCandle:
    # Broker labels are used as ordinal time. This says nothing about UTC availability.
    opened = datetime.fromtimestamp(row.time, UTC)
    closed = opened + timedelta(hours=1)
    return ClosedCandle(
        "H1",
        opened,
        EventTimes(closed, closed, closed),
        ClosedRange(Decimal(str(row.high)), Decimal(str(row.low)), Decimal(str(row.close))),
    )


def _first_cross(cut: ReviewCut, locked: LockedB, as_of_label: int) -> int | None:
    rows = {bar.time: bar for bar in cut.h1_candles if bar.time + HOUR <= as_of_label}
    for label, row in sorted(rows.items()):
        if label + HOUR <= locked.identified_label or label - HOUR not in rows:
            continue
        if ObservedBreak(
            _ordinal_candle(row), locked.reference, _ordinal_candle(rows[label - HOUR])
        ).crosses_above():
            return label + HOUR
    return None


def compare_initial_reviews(
    payload: ReviewNotes, cuts: Sequence[ReviewCut], *, synthetic: bool = False
) -> list[Comparison]:
    validate_notes(payload, cuts, synthetic=synthetic)
    initial = {note.cut_sha256: note for note in payload.notes if note.mode == "INITIAL"}
    annotated = {note.cut_sha256 for note in payload.notes}
    result = []
    for number, cut in enumerate(cuts, start=1):
        note = initial.get(cut.cut_sha256)
        if note is None:
            state: Literal["REVIEW_ONLY", "OWNER_NOT_REVIEWED"] = (
                "REVIEW_ONLY" if cut.cut_sha256 in annotated else "OWNER_NOT_REVIEWED"
            )
            result.append(Comparison(sample=number, status=state))
            continue
        if note.locked_b is None or note.assessment == "INSUFFICIENT_DATA":
            result.append(
                Comparison(
                    sample=number,
                    status="UNRESOLVED",
                    owner_assessment=note.assessment,
                    reason=note.shortfall or "NO_OWNER_LOCKED_B",
                )
            )
            continue
        first = _first_cross(cut, note.locked_b, note.as_of_label)
        result.append(
            Comparison(
                sample=number,
                status="MATCH" if first == note.bos_h1_close_label else "DISAGREEMENT",
                owner_assessment=note.assessment,
                first_engine_cross_label=first,
            )
        )
    return result

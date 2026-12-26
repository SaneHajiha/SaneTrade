"""Validate offline CX-055 annotations against the immutable replay prefix."""

from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from services.api.blind_review import HOUR, PERIOD, ReviewCut

type Assessment = Literal["B_NOT_FORMED", "NO_FRESH_BOS", "INSUFFICIENT_DATA", "CONFIRMED"]
type Shortfall = Literal["H4_CONTEXT", "H1_GAP", "NO_FOLLOWUP", "OTHER"]


class LockedB(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurrence_start: int
    occurrence_end: int
    identified_label: int
    level: Decimal
    reference: Decimal


class ReviewNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: UUID
    cut_sha256: str
    cut_version: Literal[3]
    revision: Annotated[int, Field(ge=1)]
    supersedes: UUID | None
    mode: Literal["INITIAL", "REVIEW"]
    recorded_utc: AwareDatetime
    as_of_label: int
    revealed_until_label: int
    assessment: Assessment
    locked_b: LockedB | None
    bos_h1_close_label: int | None
    shortfall: Shortfall | None
    note: Annotated[str, Field(max_length=500)]


class ReviewNotes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[3]
    data_class: Literal["OWNER_REVIEW", "SYNTHETIC"]
    seen_until: dict[str, int]
    notes: list[ReviewNote]


def _on_grid(value: Decimal, step: Decimal) -> bool:
    return value.is_finite() and 0 < value <= Decimal("1000000") and value % step == 0


def _steps(cut: ReviewCut) -> range:
    return range(cut.candles[0].time, cut.decision_label + HOUR, HOUR)


def _require_lock(cut: ReviewCut, note: ReviewNote, lock: LockedB) -> None:
    bars = {bar.time: bar for bar in cut.h1_candles}
    candle = bars.get(lock.occurrence_start)
    step = Decimal(cut.price_step)
    if (
        candle is None
        or lock.occurrence_end != candle.time + HOUR
        or not lock.occurrence_end <= lock.identified_label <= note.as_of_label
        or lock.identified_label not in _steps(cut)
        or not _on_grid(lock.level, step)
        or not _on_grid(lock.reference, step)
        or lock.level != Decimal(str(candle.low))
    ):
        raise ValueError("B must match the witnessed H1 low and reference grid before the cutoff")


def validate_annotation(cut: ReviewCut, note: ReviewNote) -> None:
    if (
        note.cut_sha256 != cut.cut_sha256
        or note.as_of_label not in _steps(cut)
        or note.revealed_until_label not in _steps(cut)
        or note.as_of_label > note.revealed_until_label
        or note.recorded_utc.utcoffset() != timedelta()
    ):
        raise ValueError("Annotation is outside its identified replay")

    lock = note.locked_b
    hours = {bar.time + HOUR: bar for bar in cut.h1_candles if bar.time + HOUR <= note.as_of_label}
    structure_at = lock.identified_label if lock else note.as_of_label
    h4_count = sum(bar.time + PERIOD <= structure_at for bar in (*cut.h4_context, *cut.candles))
    followup = [] if lock is None else [end for end in hours if end > lock.identified_label]
    if lock is not None:
        _require_lock(cut, note, lock)
    first_cross = next(
        (
            end
            for end in sorted(followup)
            if lock is not None
            and end - HOUR in hours
            and Decimal(str(hours[end - HOUR].close))
            <= lock.reference
            < Decimal(str(hours[end].close))
        ),
        None,
    )
    expected_from = lock.occurrence_end if lock else cut.candles[0].time + HOUR
    expected_through = (
        first_cross if note.assessment == "CONFIRMED" and first_cross else note.as_of_label
    )
    gap = any(end not in hours for end in range(expected_from, expected_through + HOUR, HOUR))
    finished = note.as_of_label == cut.decision_label

    if note.assessment == "INSUFFICIENT_DATA":
        valid_shortfall = {
            "H4_CONTEXT": h4_count < 5,
            "H1_GAP": gap,
            "NO_FOLLOWUP": finished and lock is not None and not followup,
            "OTHER": bool(note.note.strip()),
        }
        if note.bos_h1_close_label is None and valid_shortfall.get(note.shortfall or "", False):
            return
        raise ValueError("Insufficient data requires a matching reason")

    if h4_count < 5 or gap or note.shortfall is not None:
        raise ValueError("A conclusion requires adequate closed H4 context and contiguous H1")
    if note.assessment == "CONFIRMED":
        if first_cross is not None and note.bos_h1_close_label == first_cross:
            return
    elif note.bos_h1_close_label is None and finished:
        if note.assessment == "B_NOT_FORMED" and lock is None:
            return
        if (
            note.assessment == "NO_FRESH_BOS"
            and lock is not None
            and followup
            and first_cross is None
        ):
            return
    raise ValueError("Outcome contradicts the staged B lock or fresh BOS evidence")


def validate_notes(
    payload: ReviewNotes, cuts: Sequence[ReviewCut], *, synthetic: bool = False
) -> None:
    expected_class = "SYNTHETIC" if synthetic else "OWNER_REVIEW"
    if payload.data_class != expected_class:
        raise ValueError("Annotation cohort class mismatch")
    index = {cut.cut_sha256: cut for cut in cuts}
    for identity, at in payload.seen_until.items():
        cut = index.get(identity)
        if cut is None or at not in _steps(cut):
            raise ValueError("Invalid seen replay boundary")
    latest: dict[str, ReviewNote] = {}
    seen: set[UUID] = set()
    for note in payload.notes:
        cut = index.get(note.cut_sha256)
        if (
            cut is None
            or note.cut_version != cut.version
            or note.record_id in seen
            or payload.seen_until.get(note.cut_sha256, 0) < note.revealed_until_label
        ):
            raise ValueError("Unknown or duplicate annotation identity")
        previous = latest.get(note.cut_sha256)
        if previous is None:
            valid = note.revision == 1 and note.supersedes is None
        else:
            valid = (
                note.mode == "REVIEW"
                and note.revision == previous.revision + 1
                and note.supersedes == previous.record_id
                and note.recorded_utc >= previous.recorded_utc
                and note.revealed_until_label >= previous.revealed_until_label
            )
        if not valid or (note.mode == "INITIAL" and note.revealed_until_label != note.as_of_label):
            raise ValueError("Invalid annotation revision chain")
        validate_annotation(cut, note)
        seen.add(note.record_id)
        latest[note.cut_sha256] = note

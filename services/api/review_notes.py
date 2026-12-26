"""Validate private, unsigned CX-055 observations against freshly rebuilt cuts."""

from datetime import UTC
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter

from services.api.blind_review import HOUR, ReviewCut

type Assessment = Literal[
    "UNRESOLVED", "NO_B", "INSUFFICIENT_FOLLOWUP", "NO_FRESH_BOS", "CONFIRMED"
]


class ReviewNote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[3]
    revision: int = Field(ge=1)
    cut_sha256: str
    time_basis: Literal["UNVERIFIED_DST"]
    historical_availability: None
    recorded_utc: AwareDatetime
    decision_label: int
    visible_through: int
    assessment: Assessment
    b_bar_open: int | None
    b_level: str | None
    identified_label: int | None
    bos_reference: str | None
    bos_h1_close_label: int | None
    note: str = Field(max_length=500)


def _price(value: str | None) -> Decimal:
    if value is None or len(value) > 24:
        raise ValueError("Missing or oversized price")
    whole, dot, cents = value.partition(".")
    if not (
        whole.isascii()
        and whole.isdigit()
        and dot
        and cents.isascii()
        and cents.isdigit()
        and len(cents) == 2
        and Decimal(value) > 0
    ):
        raise ValueError("Expected positive price on the gold pip grid")
    return Decimal(value)


def check_note(note: ReviewNote, cut: ReviewCut) -> None:
    if (
        note.cut_sha256 != cut.cut_sha256
        or note.decision_label != cut.decision_label
        or note.version != cut.version
        or note.recorded_utc.utcoffset() != UTC.utcoffset(None)
    ):
        raise ValueError("Unexpected review provenance")
    start = cut.candles[0].time
    end = cut.decision_label
    cursor = note.visible_through
    if not start < cursor <= end or (cursor - start) % HOUR:
        raise ValueError("Cursor outside the sample")
    if note.assessment in ("NO_B", "UNRESOLVED"):
        if any(
            v is not None
            for v in (
                note.b_bar_open,
                note.b_level,
                note.identified_label,
                note.bos_reference,
                note.bos_h1_close_label,
            )
        ):
            raise ValueError("Unexpected annotations")
        if note.assessment == "NO_B" and (cursor != end or cut.h1_status != "COMPLETE"):
            raise ValueError("Cannot infer absence from partial coverage")
        return
    if cut.h1_status != "COMPLETE":
        raise ValueError("Incomplete hourly coverage")
    observed, known = note.b_bar_open, note.identified_label
    if observed is None or known is None or not start <= observed < known <= cursor:
        raise ValueError("Invalid B sequence")
    bars = {bar.time: bar for bar in cut.h1_candles}
    if observed not in bars or known - HOUR not in bars:
        raise ValueError("B must use closed hourly boundaries")
    if _price(note.b_level) != Decimal(str(bars[observed].low)):
        raise ValueError("B does not match the observed candle low")
    if note.assessment == "INSUFFICIENT_FOLLOWUP":
        if known != end or note.bos_reference is not None or note.bos_h1_close_label is not None:
            raise ValueError("Invalid end-of-window observation")
        return
    ref = _price(note.bos_reference)
    if note.assessment == "CONFIRMED":
        if note.bos_h1_close_label != cursor or cursor <= known:
            raise ValueError("The break must close strictly after identification")
        previous, current = bars[cursor - 2 * HOUR], bars[cursor - HOUR]
        if not Decimal(str(previous.close)) <= ref < Decimal(str(current.close)):
            raise ValueError("No fresh H1 close above the reference")
    else:
        if known >= end or cursor != end or note.bos_h1_close_label is not None:
            raise ValueError("Missing follow-up")
        for t in range(known, end, HOUR):
            if Decimal(str(bars[t - HOUR].close)) <= ref < Decimal(str(bars[t].close)):
                raise ValueError("A crossing exists in the follow-up period")


def validate_batch(raw: bytes, cuts: tuple[ReviewCut, ...]) -> list[ReviewNote]:
    """Check integrity only. Neither an identity check nor baseline approval."""
    if len(raw) > 2_000_000:
        raise ValueError("Oversized notes")

    notes = TypeAdapter(list[ReviewNote]).validate_json(raw)
    if not notes:
        raise ValueError("Empty review")
    by_id = {cut.cut_sha256: cut for cut in cuts}
    revisions: dict[str, int] = {}
    for note in notes:
        key = note.cut_sha256
        if key not in by_id or note.revision != revisions.get(key, 0) + 1:
            raise ValueError("Unknown sample or conflicting revision")
        check_note(note, by_id[key])
        revisions[key] = note.revision
    return notes

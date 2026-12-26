"""Replay portfolio loss against explicit opening equity and trading sessions."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc

type Provenance = Literal["SYNTHETIC", "VERIFIED_REAL", "UNVERIFIED_DST"]


@dataclass(frozen=True)
class TradingDay:
    label: date
    opened_at: datetime
    closed_at: datetime
    starts_week: bool

    def __post_init__(self) -> None:
        start, stop = utc(self.opened_at), utc(self.closed_at)
        if start >= stop:
            raise ValueError("Invalid trading session")
        object.__setattr__(self, "opened_at", start)
        object.__setattr__(self, "closed_at", stop)


@dataclass(frozen=True)
class Equity:
    at: datetime
    including_floating: Decimal

    def __post_init__(self) -> None:
        if not self.including_floating.is_finite():
            raise ValueError("Expected finite equity")
        object.__setattr__(self, "at", utc(self.at))


@dataclass(frozen=True)
class LossWindows:
    daily: Decimal | None
    weekly: Decimal | None
    provenance: Provenance
    reason: Literal["UNVERIFIED_DST", "CLOSED_SESSION", "MISSING_OPEN_EQUITY"] | None = None
    clock_basis: Literal["UTC_CONTROL", "BROKER_SESSION"] = "UTC_CONTROL"


def losses(
    *,
    current: Equity,
    opening_equity: tuple[Equity, ...],
    provenance: Provenance,
    venue_sessions: tuple[TradingDay, ...] | None = None,
) -> LossWindows:
    """Calendar-free UTC control or broker-session variant. Never bridge missing opens."""
    at = current.at
    day: datetime
    week: datetime | None
    basis: Literal["UTC_CONTROL", "BROKER_SESSION"] = (
        "UTC_CONTROL" if venue_sessions is None else "BROKER_SESSION"
    )
    if venue_sessions is None:
        everyday = datetime.combine(at.date(), time.min, tzinfo=UTC)
        day, week = everyday, everyday - timedelta(days=everyday.weekday())
    else:
        if provenance == "UNVERIFIED_DST":
            return LossWindows(None, None, provenance, "UNVERIFIED_DST", basis)
        if any(
            left.closed_at > right.opened_at or left.label >= right.label
            for left, right in zip(venue_sessions, venue_sessions[1:], strict=False)
        ):
            raise ValueError("Trading sessions must be chronological and disjoint")
        selected = next(
            (item for item in venue_sessions if item.opened_at <= at < item.closed_at), None
        )
        if selected is None:
            return LossWindows(None, None, provenance, "CLOSED_SESSION", basis)
        day = selected.opened_at
        week_id = selected.label.isocalendar()[:2]
        weekly_starts = tuple(
            item.opened_at
            for item in venue_sessions
            if item.label.isocalendar()[:2] == week_id
            and item.starts_week
            and item.opened_at <= day
        )
        if len(weekly_starts) > 1:
            raise ValueError("Duplicate first trading session of the week")
        week = weekly_starts[0] if weekly_starts else None
    openings = {item.at: item.including_floating for item in opening_equity if item.at <= at}
    if len(openings) != sum(item.at <= at for item in opening_equity):
        raise ValueError("Ambiguous opening equity")

    def loss(boundary: datetime | None) -> Decimal | None:
        opening = openings.get(boundary) if boundary is not None else None
        if opening is None or opening <= 0:
            return None
        return max(Decimal(0), (opening - current.including_floating) / opening)

    daily, weekly = loss(day), loss(week)
    if daily is None or weekly is None:
        return LossWindows(daily, weekly, provenance, "MISSING_OPEN_EQUITY", basis)
    return LossWindows(daily, weekly, provenance, clock_basis=basis)

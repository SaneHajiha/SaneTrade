from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("An explicit timezone is required")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class EventTimes:
    event_time: datetime
    available_at: datetime
    received_at: datetime

    def __post_init__(self) -> None:
        for field in ("event_time", "available_at", "received_at"):
            object.__setattr__(self, field, utc(getattr(self, field)))
        if not self.event_time <= self.available_at <= self.received_at:
            raise ValueError("Event, availability and receipt timestamps are out of order")


def server_wall_to_utc(label: datetime, zone: str, fold: int | None = None) -> datetime:
    if label.tzinfo is not None or fold not in (0, 1, None):
        raise ValueError("Expected naive wall time and fold 0 or 1")
    tz = ZoneInfo(zone)
    candidates = [label.replace(tzinfo=tz, fold=choice).astimezone(UTC) for choice in range(2)]
    valid = [item.astimezone(tz).replace(tzinfo=None) == label for item in candidates]
    if not any(valid):
        raise ValueError("Wall time falls in a DST gap")
    if all(valid) and candidates[0] != candidates[1] and fold is None:
        raise ValueError("Ambiguous wall time requires an explicit fold")
    if not valid[fold or 0]:
        raise ValueError("Invalid wall time fold")
    return candidates[fold or 0]


def clock_skew(observed: datetime, reference: datetime, threshold: timedelta) -> bool:
    if threshold <= timedelta():
        raise ValueError("Clock threshold must be positive")
    return abs(utc(observed) - utc(reference)) > threshold

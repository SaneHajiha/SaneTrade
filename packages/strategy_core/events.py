"""Versioned events and the deterministic boundary of the strategy reducer."""

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import ClassVar

from packages.data.timebase import EventTimes, utc


@dataclass(frozen=True)
class BarClosed:
    times: EventTimes
    opened_at: datetime
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int

    def __post_init__(self) -> None:
        opened_at = utc(self.opened_at)
        if opened_at >= self.times.event_time:
            raise ValueError("A closed bar must have a positive duration")
        if not (
            self.low_ticks <= min(self.open_ticks, self.close_ticks)
            and max(self.open_ticks, self.close_ticks) <= self.high_ticks
        ):
            raise ValueError("OHLC bounds disagree")
        object.__setattr__(self, "opened_at", opened_at)


@dataclass(frozen=True)
class Quote:
    times: EventTimes
    bid_ticks: int
    ask_ticks: int

    def __post_init__(self) -> None:
        if not 0 < self.bid_ticks <= self.ask_ticks:
            raise ValueError("Expected positive, uncrossed quotes")


@dataclass(frozen=True)
class Timer:
    times: EventTimes


@dataclass(frozen=True)
class Fill:
    times: EventTimes
    fill_ref: str
    price_ticks: int
    size_steps: int


@dataclass(frozen=True)
class AccountUpdate:
    times: EventTimes
    equity_minor: int


@dataclass(frozen=True)
class DataRevision:
    times: EventTimes
    stream: str
    from_time: datetime
    data_version: str

    def __post_init__(self) -> None:
        from_time = utc(self.from_time)
        if not self.stream or not self.data_version or from_time > self.times.available_at:
            raise ValueError("Invalid data revision")
        object.__setattr__(self, "from_time", from_time)


type Event = BarClosed | Quote | Timer | Fill | AccountUpdate | DataRevision


@dataclass(frozen=True)
class RebuildRequested:
    stream: str
    from_time: datetime
    data_version: str


@dataclass(frozen=True)
class CoreParams:
    version_id: str

    def __post_init__(self) -> None:
        if not self.version_id:
            raise ValueError("Strategy parameters must be versioned")


@dataclass(frozen=True)
class State:
    schema_version: ClassVar[int] = 1
    sequence: int = 0
    available_at: datetime | None = None
    parameter_version: str | None = None
    last_bar_close_ticks: int | None = None
    last_bid_ticks: int | None = None
    last_ask_ticks: int | None = None
    last_fill_ref: str | None = None
    equity_minor: int | None = None


def _wire(payload: dict[str, object]) -> bytes:
    canonical = {
        key: value.isoformat(timespec="microseconds") if isinstance(value, datetime) else value
        for key, value in payload.items()
    }
    return json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def serialize_state(state: State) -> bytes:
    return _wire({"schema_version": state.schema_version, **asdict(state)})


def serialize_event(event: Event) -> bytes:
    values = asdict(event)
    del values["times"]
    return _wire(
        {"schema_version": 1, "type": type(event).__name__, **asdict(event.times), **values}
    )


def state_hash(state: State) -> str:
    return hashlib.sha256(serialize_state(state)).hexdigest()


def reduce(
    state: State, event: Event, params: CoreParams
) -> tuple[State, tuple[RebuildRequested, ...]]:
    available_at = event.times.available_at
    if state.available_at is not None and available_at < state.available_at:
        raise ValueError("Events must be applied in availability order")
    if state.parameter_version is not None and state.parameter_version != params.version_id:
        raise ValueError("Replay a separate state for a different parameter version")
    state = replace(
        state,
        sequence=state.sequence + 1,
        available_at=available_at,
        parameter_version=params.version_id,
    )
    match event:
        case BarClosed(close_ticks=close):
            return replace(state, last_bar_close_ticks=close), ()
        case Quote(bid_ticks=bid, ask_ticks=ask):
            return replace(state, last_bid_ticks=bid, last_ask_ticks=ask), ()
        case Fill(fill_ref=fill_ref):
            return replace(state, last_fill_ref=fill_ref), ()
        case AccountUpdate(equity_minor=equity):
            return replace(state, equity_minor=equity), ()
        case DataRevision(stream=stream, from_time=from_time, data_version=version):
            return state, (RebuildRequested(stream, from_time, version),)
        case Timer():
            return state, ()

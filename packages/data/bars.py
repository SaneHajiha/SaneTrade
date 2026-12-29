"""Replay-safe research bar construction from explicitly clock-mapped quotes."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from packages.data.timebase import utc

type Frame = Literal["M1", "M15", "H1", "H4"]
FRAMES: dict[Frame, int] = {"M1": 60, "M15": 900, "H1": 3600, "H4": 14_400}
MT5_BID_CHANGED = 2


@dataclass(frozen=True)
class ClockSegment:
    start: datetime
    stop: datetime
    utc_offset_seconds: int

    def __post_init__(self) -> None:
        start, stop = utc(self.start), utc(self.stop)
        if start >= stop or start.microsecond or stop.microsecond:
            raise ValueError("Clock segments need increasing, whole-second UTC bounds")
        if abs(self.utc_offset_seconds) >= 86400 or self.utc_offset_seconds % 60:
            raise ValueError("Clock offset must be a whole number of minutes")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "stop", stop)


@dataclass(frozen=True)
class QuoteTick:
    event_time: datetime
    sequence: int
    bid_ticks: int
    ask_ticks: int
    native_flags: int | None = None

    def __post_init__(self) -> None:
        if self.sequence < 0 or not 0 < self.bid_ticks <= self.ask_ticks:
            raise ValueError("Invalid source ordering or quote")
        if self.native_flags is not None and not 0 <= self.native_flags <= 2**32 - 1:
            raise ValueError("Invalid MT5 quote flags")
        object.__setattr__(self, "event_time", utc(self.event_time))

    @property
    def bar_volume(self) -> int:
        """Flagged xChief quotes count Bid changes. Unflagged inputs count observations."""
        if self.native_flags is None:
            return 1
        return int(bool(self.native_flags & MT5_BID_CHANGED))


@dataclass(frozen=True)
class AggregatedBar:
    opens_utc: datetime
    closes_utc: datetime
    original_offset_seconds: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    close_spread_ticks: int
    volume: int


def build_bars(
    quotes: Iterable[QuoteTick],
    *,
    frame: Frame,
    clock: tuple[ClockSegment, ...],
    available_through: datetime,
) -> tuple[AggregatedBar, ...]:
    """Produce sparse closed preview bars, without filling closures or missing history."""
    cutoff = utc(available_through)
    if not clock or any(
        left.stop > right.start for left, right in zip(clock, clock[1:], strict=False)
    ):
        raise ValueError("Clock profile must have ordered, non-overlapping segments")
    frame_seconds = FRAMES[frame]
    duration = timedelta(seconds=frame_seconds)
    result: list[AggregatedBar] = []
    segment_index = 0
    previous_key: tuple[datetime, int] | None = None
    for tick in sorted(quotes, key=lambda item: (item.event_time, item.sequence)):
        if tick.event_time >= cutoff:
            break
        key = (tick.event_time, tick.sequence)
        if key == previous_key:
            raise ValueError("Ambiguous tick order at the same timestamp")
        previous_key = key
        while segment_index < len(clock) and tick.event_time >= clock[segment_index].stop:
            segment_index += 1
        if segment_index >= len(clock) or tick.event_time < clock[segment_index].start:
            raise ValueError("No clock segment covers the quote")
        segment = clock[segment_index]
        epoch = int(tick.event_time.timestamp())
        offset = segment.utc_offset_seconds
        start_seconds = (epoch + offset) // frame_seconds * frame_seconds - offset
        nominal_open = datetime.fromtimestamp(start_seconds, UTC)
        opening = max(segment.start, nominal_open)
        closing = min(segment.stop, nominal_open + duration)
        if closing > cutoff:
            continue
        spread = tick.ask_ticks - tick.bid_ticks
        bid = tick.bid_ticks
        prior = result[-1] if result else None
        if prior is not None and prior.opens_utc == opening:
            result[-1] = replace(
                prior,
                high_ticks=max(prior.high_ticks, bid),
                low_ticks=min(prior.low_ticks, bid),
                close_ticks=bid,
                close_spread_ticks=spread,
                volume=prior.volume + tick.bar_volume,
            )
        else:
            result.append(
                AggregatedBar(opening, closing, offset, bid, bid, bid, bid, spread, tick.bar_volume)
            )
    return tuple(result)

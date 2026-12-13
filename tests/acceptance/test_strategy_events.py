import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from packages.data.timebase import EventTimes
from packages.strategy_core.candles import classify
from packages.strategy_core.events import (
    AccountUpdate,
    BarClosed,
    CoreParams,
    DataRevision,
    Event,
    Fill,
    Quote,
    RebuildRequested,
    State,
    Timer,
    reduce,
    serialize_event,
    serialize_state,
    state_hash,
)

START = datetime(2026, 3, 16, tzinfo=UTC)
PARAMS = CoreParams("SYNTHETIC")


def times(minute: int) -> EventTimes:
    event_time = START + timedelta(minutes=minute)
    return EventTimes(event_time, event_time, event_time + timedelta(seconds=1))


def bar(minute: int, opening: int, high: int, low: int, close: int) -> BarClosed:
    stamp = times(minute)
    return BarClosed(stamp, stamp.event_time - timedelta(minutes=1), opening, high, low, close)


def test_synthetic_event_schema_and_rebuild() -> None:
    events: tuple[Event, ...] = (
        bar(1, 100, 110, 90, 105),
        Quote(times(2), 104, 106),
        Fill(times(3), "synthetic fill", 105, 1),
        AccountUpdate(times(4), 12_345),
        Timer(times(5)),
        DataRevision(times(6), "SYNTHETIC", START, "revised"),
    )
    state = State()
    for event in events:
        versioned = json.loads(serialize_event(event))
        assert versioned["schema_version"] == 1
        assert versioned["type"] == type(event).__name__
        state, followup = reduce(state, event, PARAMS)
    assert state.sequence == 6
    assert state.last_fill_ref == "synthetic fill"
    assert state.last_bar_close_ticks == 105
    assert followup == (RebuildRequested("SYNTHETIC", START, "revised"),)
    with pytest.raises(ValueError, match="availability"):
        reduce(state, events[0], PARAMS)
    with pytest.raises(ValueError, match="parameter version"):
        reduce(state, Timer(times(7)), CoreParams("separate scenario"))


@given(st.lists(st.integers(1, 10**8), max_size=30))
def test_synthetic_event_replay_has_identical_bytes(quotes: list[int]) -> None:
    with_checkpoints = State()
    uninterrupted = State()
    for index, price in enumerate(quotes):
        event = Quote(times(index), price, price + 1)
        with_checkpoints, _ = reduce(with_checkpoints, event, PARAMS)
        uninterrupted, _ = reduce(uninterrupted, event, PARAMS)
        assert serialize_state(with_checkpoints) == serialize_state(uninterrupted)
        assert state_hash(with_checkpoints) == state_hash(uninterrupted)


def test_synthetic_candle_boundaries() -> None:
    def label(candle: BarClosed, strict: bool = False, counted: bool = False) -> str:
        return classify(
            candle,
            immediate_previous=bar(1, 100, 110, 90, 105),
            last_counted=bar(0, 100, 115, 85, 105),
            doji_body_ratio=Decimal("0.10"),
            inside_ref="last_counted" if counted else "immediate_prev",
            inside_strict=strict,
        )

    assert label(bar(2, 100, 100, 100, 100)) == "DOJI"
    assert label(bar(2, 100, 110, 90, 102)) == "DOJI"
    assert label(bar(2, 100, 110, 90, 103)) == "INSIDE"
    assert label(bar(2, 100, 110, 90, 103), strict=True) == "GREEN"
    assert label(bar(2, 101, 112, 90, 98)) == "RED"
    assert label(bar(2, 101, 112, 90, 98), counted=True) == "INSIDE"

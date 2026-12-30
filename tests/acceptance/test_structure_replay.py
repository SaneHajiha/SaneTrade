from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from random import Random

from hypothesis import given, settings
from hypothesis import strategies as st

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.replay import ReplayInput, replay, revise
from packages.strategy_core.runs import RunPolicy
from packages.strategy_core.structure import StructurePolicy

BASE = datetime(2026, 3, 16, tzinfo=UTC)
POLICY = StructurePolicy(
    RunPolicy("B", 2, Decimal("0.1"), "immediate_prev", False, None, None, False),
    "G1",
    "count_as_bos",
    "close",
    None,
    None,
    None,
)


def inputs(prices: list[int]) -> tuple[ReplayInput, ...]:
    result = []
    for i, price in enumerate(prices, 1):
        time = BASE + timedelta(hours=4 * i)
        stamp = EventTimes(time, time, time)
        bar = BarClosed(stamp, time - timedelta(hours=4), price + 2, price + 3, price - 2, price)
        result.append(ReplayInput(bar, time))
    return tuple(result)


@settings(max_examples=1000, deadline=None)
@given(st.lists(st.integers(10, 1000), min_size=3, max_size=15), st.integers(1, 15))
def test_synthetic_prefix_and_resume(prices: list[int], split: int) -> None:
    data = inputs(prices)
    split = min(split, len(data) - 1)
    partial = replay(data, POLICY, through=data[split - 1].available_at)
    full = replay(data, POLICY, through=data[-1].available_at)
    resumed = replay(data[split:], POLICY, through=data[-1].available_at, resume=partial.checkpoint)
    assert partial.events + resumed.events == full.events
    assert resumed.checkpoint == full.checkpoint


def test_synthetic_late_data_preserves_original_event_stream() -> None:
    data = inputs([100, 92, 82, 72, 81])
    replacement = replace(data[1], bar=replace(data[1].bar, low_ticks=80))
    observed = replay(data, POLICY, through=data[-1].available_at)
    rerun = revise(data, replacement, data[-1].available_at + timedelta(seconds=2), "V2", POLICY)
    assert rerun.original_events_unchanged == observed.events
    assert rerun.invalidated_from == data[1].bar.times.event_time
    assert rerun.recomputed_history.checkpoint.input_hash != observed.checkpoint.input_hash


def test_twenty_seeded_tapes_preserve_all_twenty_thousand_prefixes() -> None:
    for seed in range(20):
        random = Random(seed)  # noqa: S311 - reproducible synthetic inputs
        prices = [random.randrange(50, 900) for _ in range(1_000)]
        data = inputs(prices)
        full = replay(data, POLICY, through=data[-1].available_at)
        expected = {
            available: tuple(events)
            for available, events in groupby(full.events, key=lambda event: event.available_at)
        }
        checkpoint = None
        for index, item in enumerate(data, 1):
            partial = replay((item,), POLICY, through=item.available_at, resume=checkpoint)
            assert partial.events == expected.get(item.available_at, ())
            checkpoint = partial.checkpoint
            assert checkpoint.processed == index
        assert checkpoint == full.checkpoint

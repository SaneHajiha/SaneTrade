"""Synthetic owner-rule witnesses, independent of the short random campaign."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.runs import RunPolicy
from packages.strategy_core.structure import StructurePolicy, StructureState, step_structure
from tools.structure_reference import reference


@pytest.mark.parametrize("direction", ["DOWN", "UP"])
@pytest.mark.parametrize("interrupt_after", [1, 2, 3, 4])
@pytest.mark.parametrize("inside", ["last_counted", "immediate_prev"])
def test_h4_strict_close_after_five_nonconsecutive_extremes(direction, interrupt_after, inside):
    # B and G1 are research choices for this fixture, not a baseline decision.
    policy = StructurePolicy(
        RunPolicy("B", 5, Decimal("0.1"), inside, False, None, None, False),
        "G1",
        "require_body_cross",
        "wick",
        None,
        None,
        None,
    )
    tape = [(120 - i, 122 - i, 114 - i, 116 - i) for i in range(0, 10, 2)]
    # An opposite candle makes a more extreme low, followed by a doji.
    # Neither counts nor changes the comparison extreme for the next red candle.
    tape[interrupt_after:interrupt_after] = [(109, 119, 100, 116), (114, 115, 113, 114)]
    tape.extend(
        [
            (110, 111, 106, 106),  # exactly at the confirmed boundary
            (109, 110, 104, 105),  # first close through 106
            (107, 108, 103, 107),  # wick lifts active box
            (107, 108, 103, 103),  # equality at the new boundary
            (105, 107, 101, 102),  # close through 103
        ]
    )
    state = oracle = StructureState()
    origin = datetime(2026, 3, 2, tzinfo=UTC)
    step = timedelta(hours=4)
    seen = []
    for index, (opening, high, low, close) in enumerate(tape, 1):
        if direction == "UP":
            opening, high, low, close = 250 - opening, 250 - low, 250 - high, 250 - close
        end = origin + index * step
        ready = end + timedelta(seconds=2)
        bar = BarClosed(EventTimes(end, ready, ready), end - step, opening, high, low, close)
        state, events = step_structure(state, bar, policy, atr_ticks=None)
        oracle, expected = reference(oracle, bar, policy)
        assert (state, events) == (oracle, expected)
        for event in events:
            assert event.available_at == ready
            if event.kind in {"RUN_CONFIRMED", "BOS", "BOS_OPPOSITE", "LIFT", "BOX_CREATED"}:
                seen.append((index, event.kind, event.direction))
    assert seen == [
        (7, "RUN_CONFIRMED", direction),
        (9, "BOS", direction),
        (9, "BOX_CREATED", direction),
        (10, "LIFT", direction),
        (12, "BOS", direction),
    ]

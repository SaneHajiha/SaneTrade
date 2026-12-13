from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.data.timebase import EventTimes
from packages.strategy_core.events import BarClosed
from packages.strategy_core.mitigation_stats import describe
from packages.strategy_core.runs import RunPolicy, RunState
from packages.strategy_core.structure import (
    BoxVersion,
    StructurePolicy,
    StructureState,
    owner_mitigation_zone,
    step_structure,
    wire,
)

NOW = datetime(2026, 3, 16, tzinfo=UTC)
POLICY = StructurePolicy(
    RunPolicy("B", 5, Decimal("0.1"), "immediate_prev", False, None, None, False),
    "G1",
    "count_as_bos",
    "wick",
    None,
    None,
    None,
)
BOX = BoxVersion(1, "DOWN", 50, 80, Decimal(65), None, NOW, 1)


def candle(i: int, opening: int, high: int, low: int, close: int) -> BarClosed:
    stamp = NOW + timedelta(hours=4 * i)
    return BarClosed(
        EventTimes(stamp, stamp, stamp), stamp - timedelta(hours=4), opening, high, low, close
    )


def seed() -> StructureState:
    return StructureState(
        runs=RunState(1, candle(0, 60, 67, 55, 60)), trend="DOWN", active=BOX, version=1
    )


def test_synthetic_prior_box_choch_reversal_and_hash() -> None:
    warning = candle(1, 60, 84, 55, 80)
    state, events = step_structure(seed(), warning, POLICY, atr_ticks=None)
    assert [event.kind for event in events] == ["CHOCH_WARN", "MITIGATION", "BOX_CONFIRMED"]
    assert state.trend == "DOWN" and state.active.status == "CONFIRMED"
    up = candle(2, 79, 87, 72, 81)
    reversed_state, reversal = step_structure(state, up, POLICY, atr_ticks=None)
    assert [event.kind for event in reversal] == [
        "BOS_OPPOSITE",
        "BOX_INVALIDATED",
        "RESEARCH_SIGNAL_CANDIDATE",
    ]
    assert [event.phase for event in reversal] == [1, 5, 6]
    assert reversed_state.trend == "UP" and reversed_state.active is None
    _, duplicate = step_structure(state, up, POLICY, atr_ticks=None)
    assert wire([asdict(event) for event in reversal]) == wire(
        [asdict(event) for event in duplicate]
    )
    assert len({event.prior_state_hash for event in reversal}) == 1
    assert [event.sequence for event in reversal] == list(range(4, 7))


def test_synthetic_lift_preserves_prior_version_and_ambiguity() -> None:
    state, events = step_structure(seed(), candle(1, 60, 70, 47, 50), POLICY, atr_ticks=None)
    assert [event.kind for event in events] == ["BOX_SUPERSEDED", "LIFT", "MITIGATION_AMBIGUOUS"]
    assert events[0].box == replace(BOX, status="SUPERSEDED")
    assert state.active.version == 2 and state.active.status == "TEMP"
    assert state.active.prior_midpoint == Decimal(65)
    assert owner_mitigation_zone(state.active) == (Decimal("63.5"), Decimal(80))
    assert owner_mitigation_zone(replace(state.active, direction="UP")) == (
        Decimal(47),
        Decimal("63.5"),
    )


def test_synthetic_gap_reentry_policy_and_box_expiry() -> None:
    opens_beyond = candle(1, 44, 58, 40, 50)
    for mode in ("require_body_cross", "ignore"):
        state, events = step_structure(
            seed(), opens_beyond, replace(POLICY, gap=mode), atr_ticks=None
        )
        assert not events and state.active == BOX
    state, events = step_structure(seed(), opens_beyond, POLICY, atr_ticks=None)
    assert state.active.lower == 40
    assert events[-1].kind == "LIFT"
    expired, outputs = step_structure(
        replace(seed(), runs=RunState(3, candle(2, 60, 62, 56, 59))),
        candle(3, 59, 61, 58, 60),
        replace(POLICY, max_box_age=1),
        atr_ticks=None,
    )
    assert expired.active is None and outputs[-1].kind == "BOX_EXPIRED"


def test_synthetic_mitigation_report_censors_unresolved_versions() -> None:
    current, first = step_structure(seed(), candle(1, 60, 70, 47, 50), POLICY, atr_ticks=None)
    assert current.active is not None
    result = describe(first, NOW + timedelta(hours=5))
    assert result.ambiguous_events == 1
    assert result.observed_mitigations == 0
    assert result.censored_versions == 1
    assert result.durations[0].version == 2 and result.durations[0].seconds == 3600

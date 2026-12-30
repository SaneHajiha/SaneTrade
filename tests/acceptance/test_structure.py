import hashlib
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from packages.data.timebase import EventTimes
from packages.strategy_core.candles import classify
from packages.strategy_core.events import BarClosed
from packages.strategy_core.geometry import Box, Geometry, PriorRange
from packages.strategy_core.mitigation_stats import describe
from packages.strategy_core.runs import RunPolicy, RunState
from packages.strategy_core.structure import (
    BoxVersion,
    Candidate,
    StructurePolicy,
    StructureState,
    owner_mitigation_zone,
    step_structure,
    wire,
)
from tools.differential_structure import KINDS
from tools.structure_reference import encode, reference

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


def test_synthetic_golden_candle_precedence_and_equal_boundaries() -> None:
    prior = candle(0, 60, 67, 55, 60)
    equal_range = candle(1, 58, 67, 55, 63)
    inner_doji = candle(1, 60, 65, 56, 61)

    def kind(bar: BarClosed, *, strict: bool) -> str:
        return classify(
            bar,
            immediate_previous=prior,
            last_counted=None,
            doji_body_ratio=Decimal("0.12"),
            inside_ref="immediate_prev",
            inside_strict=strict,
        )

    assert kind(equal_range, strict=False) == "INSIDE"
    assert kind(equal_range, strict=True) == "GREEN"
    assert kind(inner_doji, strict=False) == "DOJI"
    state, events = step_structure(seed(), candle(1, 54, 60, 50, 50), POLICY, atr_ticks=None)
    assert events == () and state.active == BOX


def test_synthetic_golden_confirmed_swing_box_activates_on_prior_boundary_break() -> None:
    prior = replace(seed(), pending=Candidate("DOWN", Box(48, 77, Decimal("62.5"), "G1", NOW)))
    stamp = NOW + timedelta(hours=4)
    ready = stamp + timedelta(seconds=2)
    bar = BarClosed(EventTimes(stamp, ready, ready), NOW, 48, 54, 45, 47)
    state, events = step_structure(prior, bar, POLICY, atr_ticks=None)
    assert [event.kind for event in events] == [
        "BOS",
        "BOX_SUPERSEDED",
        "BOX_CREATED",
        "RESEARCH_SIGNAL_CANDIDATE",
    ]
    assert [event.phase for event in events] == [1, 3, 3, 6]
    assert [event.sequence for event in events] == [1, 2, 3, 4]
    assert {event.available_at for event in events} == {ready}
    assert {event.prior_state_hash for event in events} == {
        hashlib.sha256(wire(asdict(prior))).hexdigest()
    }
    assert state.active is not None
    assert (state.active.lower, state.active.upper, state.active.status) == (48, 77, "TEMP")
    assert state.active.created_at == ready and state.pending is None


def test_synthetic_golden_transition_inventory() -> None:
    """A01: hand-specified transitions with an independent state and timing oracle."""
    aged = replace(seed(), runs=RunState(3, candle(2, 60, 62, 56, 59)))
    pending = replace(seed(), pending=Candidate("DOWN", Box(48, 77, Decimal("62.5"), "G1", NOW)))
    single_bar = (
        (seed(), POLICY, candle(1, 54, 60, 50, 50), ()),
        (seed(), POLICY, candle(1, 60, 84, 55, 80), ("CHOCH_WARN", "MITIGATION", "BOX_CONFIRMED")),
        (
            seed(),
            POLICY,
            candle(1, 79, 87, 72, 81),
            ("BOS_OPPOSITE", "BOX_INVALIDATED", "RESEARCH_SIGNAL_CANDIDATE"),
        ),
        (
            seed(),
            POLICY,
            candle(1, 60, 70, 47, 50),
            ("BOX_SUPERSEDED", "LIFT", "MITIGATION_AMBIGUOUS"),
        ),
        (seed(), replace(POLICY, gap="ignore"), candle(1, 44, 58, 40, 50), ()),
        (
            pending,
            POLICY,
            candle(1, 48, 54, 45, 47),
            ("BOS", "BOX_SUPERSEDED", "BOX_CREATED", "RESEARCH_SIGNAL_CANDIDATE"),
        ),
        (aged, replace(POLICY, max_box_age=1), candle(3, 59, 61, 58, 60), ("BOX_EXPIRED",)),
    )
    falling = tuple(
        (
            candle(index, close + 3, close + 5, close - 2, close),
            ("RUN_CONFIRMED",) if index == 5 else (),
        )
        for index, close in enumerate(range(100, 79, -5), 1)
    )
    fixtures = [(prior, policy, ((bar, kinds),)) for prior, policy, bar, kinds in single_bar]
    fixtures.append((StructureState(), POLICY, falling))
    observed = set()
    for engine, policy, bars in fixtures:
        independent = engine
        for candle_input, kinds in bars:
            closed = candle_input.times.event_time
            available = closed + timedelta(seconds=2)
            received = closed + timedelta(seconds=7)
            bar = replace(candle_input, times=EventTimes(closed, available, received))
            prior_digest = hashlib.sha256(encode(independent)).hexdigest()
            independent, expected_events = reference(independent, bar, policy)
            engine, issued = step_structure(engine, bar, policy, atr_ticks=None)
            assert tuple(event.kind for event in issued) == kinds
            assert issued == expected_events and wire(asdict(engine)) == encode(independent)
            assert all(
                event.available_at == available and event.prior_state_hash == prior_digest
                for event in issued
            )
            observed.update(kinds)
    assert observed == KINDS


@settings(max_examples=500, deadline=None)
@given(st.tuples(*(st.integers(40, 90) for _ in range(4))))
def test_synthetic_active_box_events_match_an_independent_transition_oracle(
    quotes: tuple[int, int, int, int],
) -> None:
    opening, _, _, close = quotes
    hi, lo = max(quotes), min(quotes)
    if close > 80:
        expected = ["BOS_OPPOSITE", "BOX_INVALIDATED", "RESEARCH_SIGNAL_CANDIDATE"]
    else:
        expected = []
        below = close in range(40, 50)
        if below:
            expected.append("BOS")
        if hi in range(81, 91):
            expected.append("CHOCH_WARN")
        lift = not below and lo in range(40, 50)
        if lift:
            expected.extend(("BOX_SUPERSEDED", "LIFT"))
        if hi in range(65, 91):
            expected.extend(("MITIGATION_AMBIGUOUS",) if lift else ("MITIGATION", "BOX_CONFIRMED"))
        if below:
            expected.append("RESEARCH_SIGNAL_CANDIDATE")
    _, events = step_structure(seed(), candle(1, opening, hi, lo, close), POLICY, atr_ticks=None)
    assert [event.kind for event in events] == expected


def test_consecutive_falling_runs_without_opposite_swing_respect_g2b_height_filter() -> None:
    pre_run = PriorRange(NOW - timedelta(hours=5), 120, 45)
    bars = [
        candle(index, close + 3, close + 5, close - 2, close)
        for index, close in enumerate(range(100, 54, -5), 1)
    ]

    def run(
        geometry: Geometry, ceiling: Decimal | None
    ) -> tuple[StructureState, list[tuple[str, ...]]]:
        state = StructureState()
        grouped = []
        for bar in bars:
            state, events = step_structure(
                state,
                bar,
                replace(POLICY, geometry=geometry, max_height_atr=ceiling),
                prior_range=pre_run,
                atr_ticks=Decimal(20),
                trace_box_wait=True,
            )
            grouped.append(tuple(event.kind for event in events))
        assert state.last_up is None and state.last_down is not None
        assert state.last_down.boundary_ticks == 53
        assert ["RUN_CONFIRMED" in row for row in grouped] == [
            index in (4, 9) for index in range(len(bars))
        ]
        return state, grouped

    strict, strict_events = run("G2", None)
    assert strict.active is None and strict.pending is None
    assert all("BOX_WAIT_ANCHOR_UNAVAILABLE" in strict_events[i] for i in (4, 9))

    fallback, events = run("G2b", None)
    assert "BOX_CREATED" in events[5]
    assert fallback.active is not None and fallback.active.midpoint == Decimal(99)
    assert fallback.pending is not None
    assert fallback.pending.geometry == Box(
        53, 120, Decimal("86.5"), "G2b", bars[-1].times.available_at
    )

    limited, limited_events = run("G2b", Decimal(3))
    assert limited.active == fallback.active and limited.pending is None
    assert "BOX_WAIT_HEIGHT_FILTER" in limited_events[9]

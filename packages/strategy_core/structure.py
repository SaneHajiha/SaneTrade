"""Causal prior-box breaks, immutable versions, and mitigation observations."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.strategy_core.events import BarClosed
from packages.strategy_core.geometry import Box, Geometry, PriorRange, build_box
from packages.strategy_core.runs import Direction, RunConfirmed, RunPolicy, RunState, step

type Status = Literal["TEMP", "CONFIRMED", "SUPERSEDED", "INVALIDATED", "EXPIRED"]
type GapPolicy = Literal["count_as_bos", "require_body_cross", "ignore"]
type MitigationMode = Literal["touch", "wick", "close"]
type PriorRangeResolver = Callable[[RunConfirmed], tuple[RunConfirmed | None, PriorRange | None]]
type BoundaryKernel = Callable[[int, int, int, int, int, int, bool], tuple[bool, ...]]


def boundary_flags(
    opening: int, high: int, low: int, close: int, near: int, far: int, down: bool
) -> tuple[bool, ...]:
    """Classify OHLC relative to an existing box using exact integer ticks."""
    if down:
        return close < near, close > far, high > far, low < near, opening < near
    return close > near, close < far, low < far, high > near, opening > near


@dataclass(frozen=True)
class BoxVersion:
    version: int
    direction: Direction
    lower: int
    upper: int
    initial_midpoint: Decimal
    prior_midpoint: Decimal | None
    created_at: datetime
    created_index: int
    status: Status = "TEMP"

    @property
    def midpoint(self) -> Decimal:
        return Decimal(self.lower + self.upper) / 2


def owner_mitigation_zone(box: BoxVersion) -> tuple[Decimal, Decimal]:
    """Return the owner's directional mitigation half. Point B is independently OPEN."""
    if box.direction == "DOWN":
        return box.midpoint, Decimal(box.upper)
    return Decimal(box.lower), box.midpoint


@dataclass(frozen=True)
class StructurePolicy:
    runs: RunPolicy
    geometry: Geometry
    gap: GapPolicy
    mitigation: MitigationMode
    max_box_age: int | None
    min_height_atr: Decimal | None
    max_height_atr: Decimal | None

    def __post_init__(self) -> None:
        if self.max_box_age is not None and self.max_box_age < 1:
            raise ValueError("Enabled box expiry must have a positive age")


@dataclass(frozen=True)
class Candidate:
    direction: Direction
    geometry: Box


@dataclass(frozen=True)
class StructureState:
    runs: RunState = RunState()
    trend: Direction | None = None
    active: BoxVersion | None = None
    pending: Candidate | None = None
    last_up: RunConfirmed | None = None
    last_down: RunConfirmed | None = None
    last_break_version: int | None = None
    version: int = 0
    sequence: int = 0


@dataclass(frozen=True)
class StructureEvent:
    sequence: int
    prior_state_hash: str
    available_at: datetime
    kind: str
    phase: int
    direction: Direction | None
    box: BoxVersion | None


def wire(value: object) -> bytes:
    def convert(item: object) -> str:
        if isinstance(item, datetime):
            return item.isoformat(timespec="microseconds")
        if isinstance(item, Decimal):
            return str(item)
        raise TypeError("Unsupported strategy state value")

    return json.dumps(value, default=convert, sort_keys=True, separators=(",", ":")).encode()


def _mitigation(
    box: BoxVersion, bar: BarClosed, previous: BarClosed | None, mode: MitigationMode
) -> Literal["MITIGATION", "MITIGATION_AMBIGUOUS"] | None:
    if previous is None or bar.times.available_at <= box.created_at or box.status != "TEMP":
        return None
    mid = box.midpoint
    down = box.direction == "DOWN"
    prior_approach = previous.close_ticks < mid if down else previous.close_ticks > mid
    if not prior_approach:
        return None
    if mode == "close":
        crossed = bar.close_ticks >= mid if down else bar.close_ticks <= mid
        return "MITIGATION" if crossed else None
    crossed = bar.high_ticks >= mid if down else bar.low_ticks <= mid
    if not crossed:
        return None
    if mode == "touch" and not bar.low_ticks <= mid <= bar.high_ticks:
        return "MITIGATION_AMBIGUOUS"
    return "MITIGATION"


def step_structure(
    prior: StructureState,
    bar: BarClosed,
    policy: StructurePolicy,
    *,
    atr_ticks: Decimal | None,
    prior_range: PriorRange | None = None,
    pre_run_range_for: PriorRangeResolver | None = None,
    trace_box_wait: bool = False,
    kernel: BoundaryKernel = boundary_flags,
) -> tuple[StructureState, tuple[StructureEvent, ...]]:
    state = prior
    emitted: list[StructureEvent] = []
    fingerprint = hashlib.sha256(wire(asdict(prior))).hexdigest()

    def emit(
        kind: str, phase: int, direction: Direction | None, box: BoxVersion | None = None
    ) -> None:
        emitted.append(
            StructureEvent(
                prior.sequence + len(emitted) + 1,
                fingerprint,
                bar.times.available_at,
                kind,
                phase,
                direction,
                box,
            )
        )

    active = prior.active
    reference = (
        active if active is not None else (prior.pending.geometry if prior.pending else None)
    )
    direction = active.direction if active else (prior.pending.direction if prior.pending else None)
    continuing = reversal = lift = False
    if reference is not None and direction is not None:
        down = direction == "DOWN"
        ref = reference.lower if down else reference.upper
        far = reference.upper if down else reference.lower
        continued_close, against_close, far_wick, same_wick, open_outside = kernel(
            bar.open_ticks, bar.high_ticks, bar.low_ticks, bar.close_ticks, ref, far, down
        )
        reversal = against_close and active is not None
        against: Direction = "UP" if down else "DOWN"
        continuing = continued_close and (
            active is None or prior.last_break_version != active.version
        )
        lift = same_wick and not continued_close and not reversal and active is not None
        if lift and open_outside:
            body_reentered = bar.close_ticks > ref if down else bar.close_ticks < ref
            lift = policy.gap == "count_as_bos" or (
                policy.gap == "require_body_cross" and body_reentered
            )
        if reversal:
            emit("BOS_OPPOSITE", 1, against, active)
            state = replace(state, trend=against, runs=state.runs.reset_structure())
        elif continuing:
            emit("BOS", 1, direction, active)
            state = replace(state, trend=direction)
        elif not continued_close:
            state = replace(state, last_break_version=None)
        if active and far_wick and not reversal:
            emit("CHOCH_WARN", 1, against, active)

    runs, confirmations = step(state.runs, bar, policy.runs)
    state = replace(state, runs=runs)
    for run in confirmations:
        emit("RUN_CONFIRMED", 2, run.direction)
        opposite = state.last_up if run.direction == "DOWN" else state.last_down
        geometry = policy.geometry
        anchor_range = prior_range
        if geometry == "G2b" and pre_run_range_for is not None:
            opposite, anchor_range = pre_run_range_for(run)
            if opposite is not None:
                geometry = "G2"
        box = build_box(
            run,
            geometry,
            last_opposite=opposite,
            pre_run_range=anchor_range,
            atr_ticks=atr_ticks,
            min_height_atr=policy.min_height_atr,
            max_height_atr=policy.max_height_atr,
        )
        if isinstance(box, Box):
            state = replace(state, pending=Candidate(run.direction, box))
        elif trace_box_wait:
            emit(f"BOX_WAIT_{box.reason}", 2, run.direction)
        state = (
            replace(state, last_up=run) if run.direction == "UP" else replace(state, last_down=run)
        )

    if active and lift:
        new_version = state.version + 1
        shifted = replace(
            active,
            version=new_version,
            lower=bar.low_ticks if active.direction == "DOWN" else active.lower,
            upper=bar.high_ticks if active.direction == "UP" else active.upper,
            status="TEMP",
            prior_midpoint=active.midpoint,
            created_at=bar.times.available_at,
            created_index=runs.index,
        )
        emit("BOX_SUPERSEDED", 3, active.direction, replace(active, status="SUPERSEDED"))
        emit("LIFT", 3, shifted.direction, shifted)
        state = replace(state, active=shifted, version=new_version, last_break_version=None)
    elif continuing and prior.pending and prior.pending.direction == direction:
        if active:
            emit("BOX_SUPERSEDED", 3, active.direction, replace(active, status="SUPERSEDED"))
        candidate = prior.pending
        new_box = BoxVersion(
            state.version + 1,
            candidate.direction,
            candidate.geometry.lower,
            candidate.geometry.upper,
            candidate.geometry.midpoint,
            None,
            bar.times.available_at,
            runs.index,
        )
        emit("BOX_CREATED", 3, new_box.direction, new_box)
        state = replace(
            state,
            active=new_box,
            version=new_box.version,
            last_break_version=new_box.version,
            pending=None if state.pending == candidate else state.pending,
        )
    elif continuing and active:
        state = replace(state, last_break_version=active.version)

    if active and (state.active == active or lift) and not reversal:
        mitigation = _mitigation(active, bar, prior.runs.prior, policy.mitigation)
        if mitigation and lift:
            mitigation = "MITIGATION_AMBIGUOUS"
        if mitigation:
            emit(mitigation, 4, active.direction, active)
        if mitigation == "MITIGATION":
            confirmed = replace(active, status="CONFIRMED")
            emit("BOX_CONFIRMED", 5, active.direction, confirmed)
            state = replace(state, active=confirmed)
    if reversal and active:
        emit("BOX_INVALIDATED", 5, active.direction, replace(active, status="INVALIDATED"))
        state = replace(state, active=None, last_break_version=None)
    current = state.active
    if (
        current
        and policy.max_box_age is not None
        and runs.index - current.created_index > policy.max_box_age
    ):
        emit("BOX_EXPIRED", 5, current.direction, replace(current, status="EXPIRED"))
        state = replace(state, active=None, last_break_version=None)
    if continuing or reversal:
        emit("RESEARCH_SIGNAL_CANDIDATE", 6, state.trend, state.active)
    return replace(state, sequence=prior.sequence + len(emitted)), tuple(emitted)

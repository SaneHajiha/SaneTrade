"""Causal rising and falling run counters over classified closed bars."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.strategy_core.candles import InsideRef, classify
from packages.strategy_core.events import BarClosed

type Direction = Literal["UP", "DOWN"]


@dataclass(frozen=True)
class RunPolicy:
    variant: Literal["A", "B", "C"]
    count: int
    doji_body_ratio: Decimal
    inside_ref: InsideRef
    inside_strict: bool
    max_span: int | None
    opposite_reset_body_ratio: Decimal | None
    reset_on_stall: bool

    def __post_init__(self) -> None:
        if not 2 <= self.count <= 15:
            raise ValueError("Run count is outside the permitted range")
        if self.max_span is not None and self.max_span < self.count:
            raise ValueError("Run span must accommodate the configured count")
        ratio = self.opposite_reset_body_ratio
        if self.variant not in ("A", "B", "C"):
            raise ValueError("Unknown run variant")
        if self.variant == "C" and (ratio is None or not ratio.is_finite() or not 0 <= ratio <= 1):
            raise ValueError("Variant C needs an explicit opposite body ratio")
        if self.variant != "C" and (ratio is not None or self.reset_on_stall):
            raise ValueError("Opposite body ratio and optional stall reset belong to variant C")


@dataclass(frozen=True)
class RunLeg:
    last_counted: BarClosed | None = None
    from_index: int = 0
    count: int = 0
    skipped: int = 0
    rally_ticks: int = 0
    started_at: datetime | None = None
    counted_high: int | None = None
    counted_low: int | None = None
    body_high: int | None = None
    body_low: int | None = None


@dataclass(frozen=True)
class RunState:
    index: int = 0
    prior: BarClosed | None = None
    up: RunLeg = RunLeg()
    down: RunLeg = RunLeg()

    def reset_structure(self) -> "RunState":
        return replace(self, up=RunLeg(), down=RunLeg())


@dataclass(frozen=True)
class RunConfirmed:
    direction: Direction
    available_at: datetime
    boundary_ticks: int
    span: int
    skipped: int
    largest_opposite_rally_ticks: int
    started_at: datetime
    counted_high: int
    counted_low: int
    body_high: int
    body_low: int


def _advance(
    direction: Direction, leg: RunLeg, bar: BarClosed, state: RunState, policy: RunPolicy
) -> tuple[RunLeg, RunConfirmed | None]:
    index = state.index
    if leg.count and policy.max_span is not None and index - leg.from_index >= policy.max_span:
        leg = RunLeg()
    last = leg.last_counted
    category = classify(
        bar,
        immediate_previous=state.prior,
        last_counted=last,
        doji_body_ratio=policy.doji_body_ratio,
        inside_ref=policy.inside_ref,
        inside_strict=policy.inside_strict,
    )
    rising = direction == "UP"
    expected = "GREEN" if rising else "RED"
    opposite = "RED" if rising else "GREEN"
    extreme = bar.high_ticks if rising else -bar.low_ticks
    prior_extreme = None if last is None else last.high_ticks if rising else -last.low_ticks
    if category == expected and (prior_extreme is None or extreme > prior_extreme):
        started = index if last is None else leg.from_index
        started_at = leg.started_at or bar.times.available_at
        top, bottom = max(bar.open_ticks, bar.close_ticks), min(bar.open_ticks, bar.close_ticks)
        high = (
            max(leg.counted_high, bar.high_ticks)
            if leg.counted_high is not None
            else bar.high_ticks
        )
        low = min(leg.counted_low, bar.low_ticks) if leg.counted_low is not None else bar.low_ticks
        body_high = max(leg.body_high, top) if leg.body_high is not None else top
        body_low = min(leg.body_low, bottom) if leg.body_low is not None else bottom
        advanced = replace(
            leg,
            last_counted=bar,
            from_index=started,
            count=leg.count + 1,
            started_at=started_at,
            counted_high=high,
            counted_low=low,
            body_high=body_high,
            body_low=body_low,
        )
        if advanced.count == policy.count:
            return RunLeg(), RunConfirmed(
                direction,
                bar.times.available_at,
                extreme if rising else -extreme,
                index - started + 1,
                advanced.skipped,
                advanced.rally_ticks,
                started_at,
                high,
                low,
                body_high,
                body_low,
            )
        return advanced, None
    if last is None or policy.variant == "A":
        return RunLeg(), None
    ratio = policy.opposite_reset_body_ratio
    if policy.variant == "C":
        if category == expected and policy.reset_on_stall:
            return RunLeg(), None
        if category == opposite and ratio is not None:
            numerator, denominator = ratio.as_integer_ratio()
            body = abs(bar.close_ticks - bar.open_ticks)
            if body * denominator > (bar.high_ticks - bar.low_ticks) * numerator:
                return RunLeg(), None
    excursion = last.high_ticks - bar.low_ticks if rising else bar.high_ticks - last.low_ticks
    return replace(leg, skipped=leg.skipped + 1, rally_ticks=max(leg.rally_ticks, excursion)), None


def step(
    state: RunState, bar: BarClosed, policy: RunPolicy
) -> tuple[RunState, tuple[RunConfirmed, ...]]:
    if state.prior and (
        bar.times.event_time <= state.prior.times.event_time
        or bar.times.available_at < state.prior.times.available_at
    ):
        raise ValueError("Run input must be strictly ordered by closed bar time")
    up, rising = _advance("UP", state.up, bar, state, policy)
    down, falling = _advance("DOWN", state.down, bar, state, policy)
    return RunState(state.index + 1, bar, up, down), tuple(
        event for event in (rising, falling) if event is not None
    )

"""Box construction for a confirmed run and explicit geometry policy."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.runs import RunConfirmed

type Geometry = Literal["G1", "G2", "G2b", "G3"]


@dataclass(frozen=True)
class PriorRange:
    available_at: datetime
    high: int
    low: int

    def __post_init__(self) -> None:
        if self.high < self.low:
            raise ValueError("Invalid prior range")
        object.__setattr__(self, "available_at", utc(self.available_at))


@dataclass(frozen=True)
class Box:
    lower: int
    upper: int
    midpoint: Decimal
    geometry: Geometry
    available_at: datetime


@dataclass(frozen=True)
class Wait:
    reason: Literal["ANCHOR_UNAVAILABLE", "INVALID_BOUNDS", "INVALID_ATR", "HEIGHT_FILTER"]


def build_box(
    run: RunConfirmed,
    geometry: Geometry,
    *,
    last_opposite: RunConfirmed | None,
    pre_run_range: PriorRange | None,
    atr_ticks: Decimal | None,
    min_height_atr: Decimal | None,
    max_height_atr: Decimal | None,
) -> Box | Wait:
    if any(
        not value.is_finite() or value < 0
        for value in (min_height_atr, max_height_atr)
        if value is not None
    ):
        raise ValueError("Height filters must be finite and nonnegative")
    if (
        min_height_atr is not None
        and max_height_atr is not None
        and min_height_atr > max_height_atr
    ):
        raise ValueError("Inverted height filters")
    rising = run.direction == "UP"
    if geometry == "G1":
        anchor = run.counted_low if rising else run.counted_high
    elif geometry == "G3":
        anchor = run.body_low if rising else run.body_high
    elif geometry == "G2":
        if (
            last_opposite is None
            or last_opposite.direction == run.direction
            or last_opposite.available_at >= run.started_at
        ):
            return Wait("ANCHOR_UNAVAILABLE")
        anchor = last_opposite.boundary_ticks
    elif geometry == "G2b":
        if pre_run_range is None or pre_run_range.available_at >= run.started_at:
            return Wait("ANCHOR_UNAVAILABLE")
        anchor = pre_run_range.low if rising else pre_run_range.high
    else:
        raise ValueError("Unknown geometry")
    lower, upper = (anchor, run.boundary_ticks) if rising else (run.boundary_ticks, anchor)
    if upper <= lower:
        return Wait("INVALID_BOUNDS")
    if min_height_atr is not None or max_height_atr is not None:
        if atr_ticks is None or not atr_ticks.is_finite() or atr_ticks <= 0:
            return Wait("INVALID_ATR")
        height = Decimal(upper - lower)
        if (min_height_atr is not None and height < atr_ticks * min_height_atr) or (
            max_height_atr is not None and height > atr_ticks * max_height_atr
        ):
            return Wait("HEIGHT_FILTER")
    return Box(lower, upper, Decimal(upper + lower) / 2, geometry, run.available_at)

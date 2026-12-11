"""Classify closed candles without resolving OPEN strategy choices."""

from decimal import Decimal
from typing import Literal

from packages.strategy_core.events import BarClosed

type CandleClass = Literal["DOJI", "INSIDE", "GREEN", "RED"]
type InsideRef = Literal["immediate_prev", "last_counted"]


def classify(
    bar: BarClosed,
    *,
    immediate_previous: BarClosed | None,
    last_counted: BarClosed | None,
    doji_body_ratio: Decimal,
    inside_ref: InsideRef,
    inside_strict: bool,
) -> CandleClass:
    if not doji_body_ratio.is_finite() or not 0 <= doji_body_ratio <= 1:
        raise ValueError("Doji ratio must be between zero and one")
    if inside_ref not in ("immediate_prev", "last_counted"):
        raise ValueError("Unknown inside reference policy")
    body = abs(bar.open_ticks - bar.close_ticks)
    span = bar.high_ticks - bar.low_ticks
    numerator, denominator = doji_body_ratio.as_integer_ratio()
    if body * denominator <= span * numerator:
        return "DOJI"
    reference = immediate_previous if inside_ref == "immediate_prev" else last_counted
    if reference is not None:
        if reference.times.event_time >= bar.times.event_time:
            raise ValueError("Inside reference must precede the current bar")
        if reference.times.available_at > bar.times.available_at:
            raise ValueError("Inside reference is unavailable")
        if inside_strict:
            inside = reference.low_ticks < bar.low_ticks and bar.high_ticks < reference.high_ticks
        else:
            inside = reference.low_ticks <= bar.low_ticks and bar.high_ticks <= reference.high_ticks
        if inside:
            return "INSIDE"
    return "GREEN" if bar.close_ticks > bar.open_ticks else "RED"

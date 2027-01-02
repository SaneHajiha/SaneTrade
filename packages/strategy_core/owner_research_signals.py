"""Causal inputs for the explicitly selected owner research candidate."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from packages.data.timebase import EventTimes, utc
from packages.strategy_core.atr import ClosedRange, atr_series
from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.signals import Signal
from packages.strategy_core.structure import BoxVersion


@dataclass(frozen=True)
class ClosedCandle:
    frame: Literal["H1", "H4"]
    opened_at: datetime
    times: EventTimes
    prices: ClosedRange

    def __post_init__(self) -> None:
        opened_at = utc(self.opened_at)
        if self.times.event_time != opened_at + timedelta(hours=1 if self.frame == "H1" else 4):
            raise ValueError("Expected the close of the declared timeframe")
        object.__setattr__(self, "opened_at", opened_at)


@dataclass(frozen=True)
class ObservedBreak:
    candle: ClosedCandle
    reference_ticks: Decimal
    previous_candle: ClosedCandle | None = None

    def __post_init__(self) -> None:
        if not self.reference_ticks.is_finite() or self.reference_ticks <= 0:
            raise ValueError("BOS requires a positive reference level")

    def crosses_above(self) -> bool:
        previous = self.previous_candle
        return (
            previous is not None
            and previous.frame == self.candle.frame
            and previous.times.event_time == self.candle.opened_at
            and previous.times.available_at <= self.candle.times.available_at
            and previous.prices.close <= self.reference_ticks < self.candle.prices.close
        )


@dataclass(frozen=True)
class ConfirmedLow:
    level_ticks: Decimal
    observed_at: datetime
    identified_at: datetime

    def __post_init__(self) -> None:
        observed, identified = utc(self.observed_at), utc(self.identified_at)
        if not self.level_ticks.is_finite() or self.level_ticks <= 0 or identified <= observed:
            raise ValueError("The low must have a later confirmation")
        object.__setattr__(self, "observed_at", observed)
        object.__setattr__(self, "identified_at", identified)


def fixed_short(
    identity: str, bos: ObservedBreak, box: BoxVersion, *, as_of: datetime
) -> Signal | None:
    candle = bos.candle
    if (
        not identity
        or box.direction != "DOWN"
        or box.status not in ("TEMP", "CONFIRMED")
        or candle.frame != "H4"
        or candle.times.event_time < box.created_at
        or candle.times.available_at > utc(as_of)
        or not 0 < candle.prices.close < bos.reference_ticks
    ):
        return None
    return Signal(
        identity,
        candle.times.available_at,
        "SHORT",
        box.version,
        "trend",
        candle.prices.close,
        box.midpoint,
        bos_reference_ticks=bos.reference_ticks,
    )


def fixed_counter_buy(
    identity: str,
    low: ConfirmedLow,
    bos: ObservedBreak,
    box: BoxVersion,
    *,
    confirmation_quote: ObservedQuote,
    as_of: datetime,
) -> Signal | None:
    candle = bos.candle
    available = candle.times.available_at
    if (
        not identity
        or box.direction != "DOWN"
        or box.status not in ("TEMP", "CONFIRMED")
        or candle.frame != "H1"
        or not box.created_at <= low.observed_at < low.identified_at < candle.times.event_time
        or available > utc(as_of)
        or not bos.crosses_above()
        or candle.prices.close >= box.midpoint
        or confirmation_quote.available_at != available
        or confirmation_quote.ask_ticks >= box.midpoint
    ):
        return None
    return Signal(
        identity,
        available,
        "LONG",
        box.version,
        "countertrend",
        candle.prices.close,
        box.midpoint,
        bos_reference_ticks=bos.reference_ticks,
        box_bottom_ticks=Decimal(box.lower),
    )


def last_closed_h4_atr(
    candles: tuple[ClosedCandle, ...], *, as_of: datetime, smoothing: Literal["sma_tr", "wilder"]
) -> Decimal | None:
    return closed_h4_atr_at(candles, (as_of,), smoothing=smoothing)[0]


def closed_h4_atr_at(
    candles: tuple[ClosedCandle, ...],
    cutoffs: tuple[datetime, ...],
    *,
    period: int = 14,
    smoothing: Literal["sma_tr", "wilder"],
) -> tuple[Decimal | None, ...]:
    """Evaluate the causal ATR prefix at each decision, in input price units."""
    if any(c.frame != "H4" for c in candles) or any(
        a.times.event_time >= b.times.event_time or a.times.available_at > b.times.available_at
        for a, b in zip(candles, candles[1:], strict=False)
    ):
        raise ValueError("Expected chronological H4 observations")
    availability = tuple(bar.times.available_at for bar in candles)
    series = atr_series(
        (c.prices for c in candles),
        period=period,
        smoothing=smoothing,
    )
    with_empty_prefix = (None, *series)
    return tuple(with_empty_prefix[bisect_right(availability, utc(cutoff))] for cutoff in cutoffs)

"""Price-unit ATR on chronologically ordered closed candles and explicit pip conversion."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True)
class ClosedRange:
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self) -> None:
        prices = (self.high, self.low, self.close)
        if not all(isinstance(value, Decimal) and value.is_finite() for value in prices):
            raise ValueError("Closed candle prices must be finite Decimal values")
        if not self.low <= self.close <= self.high:
            raise ValueError("Closed candle requires low <= close <= high")


def atr_series(
    candles: Iterable[ClosedRange],
    *,
    period: int = 14,
    smoothing: Literal["sma_tr", "wilder"] = "sma_tr",
) -> list[Decimal | None]:
    """The first bar has no previous close and does not enter the seed."""
    if type(period) is not int or period < 1:
        raise ValueError("ATR period must be a positive integer")
    if smoothing not in ("sma_tr", "wilder"):
        raise ValueError("Unknown ATR smoothing")

    result: list[Decimal | None] = []
    ranges: deque[Decimal] = deque()
    total = Decimal(0)
    previous_close: Decimal | None = None
    average: Decimal | None = None
    for bar in candles:
        if previous_close is not None:
            current_range = max(
                bar.high - bar.low,
                abs(bar.high - previous_close),
                abs(bar.low - previous_close),
            )
            ranges.append(current_range)
            total += current_range
            if len(ranges) > period:
                total -= ranges.popleft()
            if len(ranges) == period:
                if average is None or smoothing == "sma_tr":
                    average = total / period
                else:
                    average = (average * (period - 1) + current_range) / period
        result.append(average)
        previous_close = bar.close
    return result


def _check_pip_size(pip_size: Decimal) -> None:
    if not isinstance(pip_size, Decimal) or not pip_size.is_finite() or pip_size <= 0:
        raise ValueError("pip_size must be an explicit, positive Decimal")


def pips_to_price(pips: Decimal, *, pip_size: Decimal) -> Decimal:
    """Convert pips to a price movement without choosing a broker policy."""
    _check_pip_size(pip_size)
    if not isinstance(pips, Decimal) or not pips.is_finite():
        raise ValueError("Pip distance must be a finite Decimal")
    return pips * pip_size


def price_to_pips(movement: Decimal, *, pip_size: Decimal) -> Decimal:
    _check_pip_size(pip_size)
    if not isinstance(movement, Decimal) or not movement.is_finite():
        raise ValueError("Price movement must be a finite Decimal")
    return movement / pip_size

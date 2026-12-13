"""Parameterized research-only execution costs on selected Bid/Ask observations."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc

type Side = Literal["LONG", "SHORT"]
type ScenarioName = Literal["low", "base", "high"]


@dataclass(frozen=True)
class ObservedQuote:
    available_at: datetime
    bid_ticks: int
    ask_ticks: int

    def __post_init__(self) -> None:
        if not 0 < self.bid_ticks <= self.ask_ticks:
            raise ValueError("Expected finite, uncrossed quote on the tick grid")
        object.__setattr__(self, "available_at", utc(self.available_at))


@dataclass(frozen=True)
class Scenario:
    name: ScenarioName
    spread_multiplier: Decimal
    entry_slippage_ticks: int
    exit_slippage_ticks: int
    entry_commission_per_lot: Decimal
    exit_commission_per_lot: Decimal
    entry_delay: timedelta
    entry_window: timedelta | None = None

    def __post_init__(self) -> None:
        if self.name not in ("low", "base", "high"):
            raise ValueError("Unknown cost scenario")
        if any(
            not value.is_finite() or value < 0
            for value in (
                self.spread_multiplier,
                self.entry_commission_per_lot,
                self.exit_commission_per_lot,
            )
        ):
            raise ValueError("Spread scale and commissions must be finite and nonnegative")
        if (
            min(self.entry_slippage_ticks, self.exit_slippage_ticks) < 0
            or self.entry_delay < timedelta()
            or (self.entry_window is not None and self.entry_window <= timedelta())
        ):
            raise ValueError("Invalid slippage, entry delay or entry window")


@dataclass(frozen=True)
class Rollover:
    rate_per_lot_cash: Decimal
    multiplier: int

    def __post_init__(self) -> None:
        if not self.rate_per_lot_cash.is_finite() or self.multiplier not in (1, 3):
            raise ValueError("Expected a finite rollover rate and multiplier 1 or 3")


@dataclass(frozen=True)
class CostResult:
    scenario: Scenario
    mid_move_ticks: Decimal
    spread_cash: Decimal
    slippage_cash: Decimal
    commission_cash: Decimal
    swap_cash_delta: Decimal
    total_cost_cash: Decimal
    net_cash: Decimal
    net_r: Decimal
    break_even_move_ticks: Decimal


def estimate_cost(
    *,
    scenario: Scenario,
    side: Side,
    signal_available_at: datetime,
    entry: ObservedQuote,
    exit_quote: ObservedQuote,
    tick_value_per_lot: Decimal,
    lots: Decimal,
    risk_cash: Decimal,
    rollovers: tuple[Rollover, ...],
) -> CostResult:
    """Use caller-selected executable quotes and rollovers without inferring broker time."""
    if side not in ("LONG", "SHORT"):
        raise ValueError("Unknown trade side")
    if entry.available_at < utc(signal_available_at) + scenario.entry_delay:
        raise ValueError("Entry quote precedes the configured delay")
    if exit_quote.available_at < entry.available_at:
        raise ValueError("Exit quote precedes entry")
    if any(not value.is_finite() or value <= 0 for value in (tick_value_per_lot, lots, risk_cash)):
        raise ValueError("Tick value, volume and risk must be explicit, finite and positive")
    cash_per_tick = tick_value_per_lot * lots
    entry_mid = Decimal(entry.bid_ticks + entry.ask_ticks) / 2
    exit_mid = Decimal(exit_quote.bid_ticks + exit_quote.ask_ticks) / 2
    move = exit_mid - entry_mid if side == "LONG" else entry_mid - exit_mid
    spread = (
        Decimal(entry.ask_ticks - entry.bid_ticks + exit_quote.ask_ticks - exit_quote.bid_ticks)
        / 2
        * scenario.spread_multiplier
        * cash_per_tick
    )
    slippage = (scenario.entry_slippage_ticks + scenario.exit_slippage_ticks) * cash_per_tick
    commission = lots * (scenario.entry_commission_per_lot + scenario.exit_commission_per_lot)
    swap = lots * sum((item.rate_per_lot_cash * item.multiplier for item in rollovers), Decimal(0))
    cost = spread + slippage + commission - swap
    net = move * cash_per_tick - cost
    return CostResult(
        scenario,
        move,
        spread,
        slippage,
        commission,
        swap,
        cost,
        net,
        net / risk_cash,
        cost / cash_per_tick,
    )

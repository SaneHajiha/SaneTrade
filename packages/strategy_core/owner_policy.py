"""Confirmed owner inputs. Entry-relative examples do not select a stop anchor."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from packages.strategy_core.atr import pips_to_price

PIP_SIZE_USD = Decimal("0.01")
FIXED_STOP_PIPS = Decimal(20)
FIXED_TARGET_PIPS = Decimal(40)
INITIAL_LOTS = Decimal("0.01")
ATR_PERIOD = 14
ATR_TIMEFRAME = "H4"
ATR_STOP_MULTIPLIER = Decimal(1)
ATR_TARGET_MULTIPLIER = Decimal(2)


@dataclass(frozen=True)
class ContractCheck:
    stop_on_grid: bool
    target_on_grid: bool
    volume_on_grid: bool
    spread_to_stop: Decimal
    ticks_after_stop_and_spread: Decimal
    stop_inside_minimum: bool
    stop_inside_freeze_distance: bool


def entry_relative_examples(
    entry: Decimal, side: Literal["LONG", "SHORT"]
) -> tuple[Decimal, Decimal]:
    if not entry.is_finite() or entry <= 0 or side not in ("LONG", "SHORT"):
        raise ValueError("An example requires a positive entry and a direction")
    direction = 1 if side == "LONG" else -1
    return (
        entry - direction * pips_to_price(FIXED_STOP_PIPS, pip_size=PIP_SIZE_USD),
        entry + direction * pips_to_price(FIXED_TARGET_PIPS, pip_size=PIP_SIZE_USD),
    )


def check_contract(
    *,
    point: Decimal,
    tick_size: Decimal,
    spread_points: int,
    stops_points: int,
    freeze_points: int,
    lot_min: Decimal,
    lot_step: Decimal,
    lot_max: Decimal,
) -> ContractCheck:
    if not all(
        item.is_finite() and item > 0 for item in (point, tick_size, lot_min, lot_step, lot_max)
    ):
        raise ValueError("Contract units must be finite and positive")
    if min(spread_points, stops_points, freeze_points) < 0 or lot_min > lot_max:
        raise ValueError("Contract constraints are invalid")
    stop = PIP_SIZE_USD * FIXED_STOP_PIPS
    target = PIP_SIZE_USD * FIXED_TARGET_PIPS
    spread = point * spread_points
    remaining = stop - spread
    return ContractCheck(
        stop % tick_size == 0,
        target % tick_size == 0,
        lot_min <= INITIAL_LOTS <= lot_max and (INITIAL_LOTS - lot_min) % lot_step == 0,
        spread / stop,
        remaining / tick_size,
        remaining < stops_points * point,
        remaining < freeze_points * point,
    )

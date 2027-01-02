"""Causal research signals and immutable hypothetical exits. No execution adapter."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.atr import pips_to_price
from packages.strategy_core.structure import BoxVersion

FIXED_STOP_PRICE_V1 = Decimal(20)
FIXED_TARGET_PRICE_V1 = Decimal(40)

type FixedPolicy = Literal["LEGACY_SYNTHETIC", "OWNER_CANDIDATE", "OWNER_ABSOLUTE_V1"]

type Side = Literal["LONG", "SHORT"]
type Phase = Literal["IDLE", "B_TOUCHED", "WAIT_RETURN", "ENTRY", "EXPIRED", "INVALIDATED"]
type Frame = Literal["M15", "H1", "H4"]
type Portfolio = Literal["FIXED", "ATR", "ATR_A", "ATR_B"]


@dataclass(frozen=True)
class Signal:
    breakout_id: str
    available_at: datetime
    side: Side
    box_version: int
    mode: Literal["trend", "countertrend"]
    reference_price: Decimal
    midpoint: Decimal
    bos_reference_ticks: Decimal | None = None
    box_bottom_ticks: Decimal | None = None


@dataclass(frozen=True)
class CounterState:
    breakout_id: str
    phase: Phase = "IDLE"
    first_confirmation: int | None = None
    last_observation: datetime | None = None


@dataclass(frozen=True)
class CounterObservation:
    available_at: datetime
    h4_index: int
    price: Decimal
    reference_price: Decimal
    b_touched: bool
    confirmation: Frame | None
    invalidated: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "available_at", utc(self.available_at))
        if self.h4_index < 0 or not self.price.is_finite() or not self.reference_price.is_finite():
            raise ValueError("Invalid signal observation")


@dataclass(frozen=True)
class CounterPolicy:
    b_source: Literal["OPEN", "SYNTHETIC", "OWNER"]
    confirmation: Frame
    expiry_h4: int
    max_entry_ticks: Decimal
    require_confirmed_box: bool

    def __post_init__(self) -> None:
        if self.expiry_h4 < 1 or not self.max_entry_ticks.is_finite() or self.max_entry_ticks < 0:
            raise ValueError("Entry distance and expiry must be explicit")


def trend_signal(
    breakout_id: str,
    available_at: datetime,
    close_ticks: Decimal,
    proposed_fill: Decimal,
    max_entry_ticks: Decimal,
    box: BoxVersion,
) -> Signal | None:
    available_at = utc(available_at)
    if not breakout_id or not all(
        item.is_finite() for item in (close_ticks, proposed_fill, max_entry_ticks)
    ):
        raise ValueError("Missing or invalid trend signal input")
    if (
        box.status not in ("TEMP", "CONFIRMED")
        or available_at < box.created_at
        or max_entry_ticks < 0
        or abs(proposed_fill - close_ticks) > max_entry_ticks
        or (box.direction == "DOWN" and close_ticks >= box.lower)
        or (box.direction == "UP" and close_ticks <= box.upper)
    ):
        return None
    return Signal(
        breakout_id,
        available_at,
        "SHORT" if box.direction == "DOWN" else "LONG",
        box.version,
        "trend",
        close_ticks,
        box.midpoint,
    )


def counter_step(
    state: CounterState, item: CounterObservation, box: BoxVersion, policy: CounterPolicy
) -> tuple[CounterState, Signal | None]:
    if state.last_observation is not None and item.available_at <= state.last_observation:
        raise ValueError("Countertrend observations must arrive in strictly increasing order")
    if not state.breakout_id:
        raise ValueError("Breakout identity is required")
    state = replace(state, last_observation=item.available_at)
    if state.phase in ("ENTRY", "EXPIRED", "INVALIDATED"):
        return state, None
    if item.invalidated or box.status in ("SUPERSEDED", "INVALIDATED", "EXPIRED"):
        return replace(state, phase="INVALIDATED"), None
    if (
        policy.b_source == "OPEN"
        or item.available_at <= box.created_at
        or (policy.require_confirmed_box and box.status != "CONFIRMED")
    ):
        return state, None
    if (
        state.first_confirmation is not None
        and item.h4_index >= state.first_confirmation + policy.expiry_h4
    ):
        return replace(state, phase="EXPIRED"), None
    if state.phase == "IDLE":
        return (replace(state, phase="B_TOUCHED"), None) if item.b_touched else (state, None)

    long = box.direction == "DOWN"
    inside = item.price < box.midpoint if long else item.price > box.midpoint
    if state.phase == "WAIT_RETURN":
        return (replace(state, phase="B_TOUCHED"), None) if inside else (state, None)
    if item.confirmation != policy.confirmation:
        return state, None
    first = state.first_confirmation if state.first_confirmation is not None else item.h4_index
    if not inside or abs(item.price - item.reference_price) > policy.max_entry_ticks:
        return replace(state, phase="WAIT_RETURN", first_confirmation=first), None
    return replace(state, phase="ENTRY", first_confirmation=first), Signal(
        state.breakout_id,
        item.available_at,
        "LONG" if long else "SHORT",
        box.version,
        "countertrend",
        item.reference_price,
        box.midpoint,
    )


@dataclass(frozen=True)
class ExitPlan:
    signal: Signal
    portfolio: Portfolio
    fill_ticks: Decimal
    stop_ticks: Decimal
    target_ticks: Decimal


def plan_exits(
    signal: Signal,
    fill_ticks: Decimal,
    *,
    tick_size: Decimal,
    pip_size: Decimal | None,
    atr_ticks: Decimal | None,
    atr_reward_multiple: Decimal | None,
    fixed_policy: FixedPolicy = "LEGACY_SYNTHETIC",
    research_atr: tuple[Decimal, Decimal] | None = None,
    fixed_distances: tuple[Decimal, Decimal] = (FIXED_STOP_PRICE_V1, FIXED_TARGET_PRICE_V1),
) -> tuple[ExitPlan, ...]:
    """Keep distinct portfolios. Undefined pip or ATR reward produces no invented plan."""
    if not tick_size.is_finite() or tick_size <= 0 or not fill_ticks.is_finite():
        raise ValueError("Invalid tick grid or hypothetical fill")
    if fixed_policy != "LEGACY_SYNTHETIC":
        absolute = fixed_policy == "OWNER_ABSOLUTE_V1"
        distances = (
            fixed_distances
            if absolute
            else (
                (
                    pips_to_price(Decimal(20), pip_size=pip_size),
                    pips_to_price(Decimal(40), pip_size=pip_size),
                )
                if pip_size is not None
                else None
            )
        )
        fixed = (
            _owner_fixed_exit(signal, fill_ticks, tick_size, distances, absolute=absolute)
            if distances is not None
            else ()
        )
        if atr_ticks is None:
            return fixed
        if not atr_ticks.is_finite() or atr_ticks <= 0 or atr_reward_multiple != Decimal(2):
            raise ValueError("Owner ATR requires a positive width and a target of twice that width")
        stop_factor, target_factor = research_atr or (Decimal(1), Decimal(2))
        if not all(v.is_finite() and v > 0 for v in (stop_factor, target_factor)):
            raise ValueError("Invalid research ATR factors")
        return fixed + _owner_atr_exits(
            signal, fill_ticks, atr_ticks * stop_factor, atr_ticks * target_factor
        )
    orientation = 1 if signal.side == "LONG" else -1
    result: list[ExitPlan] = []
    if pip_size is not None:
        stop_width = pips_to_price(Decimal(20), pip_size=pip_size) / tick_size
        target_width = pips_to_price(Decimal(40), pip_size=pip_size) / tick_size
        target = (
            signal.midpoint
            if signal.mode == "countertrend"
            else fill_ticks + orientation * target_width
        )
        if orientation * (target - fill_ticks) > 0:
            result.append(
                ExitPlan(
                    signal,
                    "FIXED",
                    fill_ticks,
                    fill_ticks - orientation * stop_width,
                    target,
                )
            )
    if signal.mode == "trend" and atr_ticks is not None and atr_reward_multiple is not None:
        if (
            not atr_ticks.is_finite()
            or atr_ticks <= 0
            or not atr_reward_multiple.is_finite()
            or atr_reward_multiple <= 0
        ):
            raise ValueError("ATR and reward multiple must be finite and positive")
        result.append(
            ExitPlan(
                signal,
                "ATR",
                fill_ticks,
                fill_ticks - orientation * atr_ticks,
                fill_ticks + orientation * atr_ticks * atr_reward_multiple,
            )
        )
    return tuple(result)


def _owner_fixed_exit(
    signal: Signal,
    fill: Decimal,
    tick_size: Decimal,
    distances: tuple[Decimal, Decimal],
    *,
    absolute: bool,
) -> tuple[ExitPlan, ...]:
    if any(not value.is_finite() or value <= 0 for value in distances):
        raise ValueError("Fixed price distances must be finite and positive")
    stop_width, target_width = (value / tick_size for value in distances)
    if any(v != v.to_integral_value() for v in (stop_width, target_width, fill)):
        return ()
    if signal.side == "SHORT" and signal.mode == "trend":
        bos_level = signal.bos_reference_ticks
        if (
            bos_level is None
            or not bos_level.is_finite()
            or not bos_level > signal.reference_price > 0
        ):
            return ()
        stop, target = bos_level + stop_width, fill - target_width
        ordered = 0 < target < fill < stop
    elif signal.side == "LONG" and signal.mode == "countertrend":
        anchor = signal.box_bottom_ticks if absolute else fill
        if anchor is None or not anchor.is_finite():
            return ()
        stop, target = anchor - stop_width, signal.midpoint
        ordered = target.is_finite() and 0 < stop < fill < target
    else:
        return ()
    if not ordered or any(v != v.to_integral_value() for v in (stop, target)):
        return ()
    return (ExitPlan(signal, "FIXED", fill, stop, target),)


def _owner_atr_exits(
    signal: Signal, fill: Decimal, atr: Decimal, reward: Decimal
) -> tuple[ExitPlan, ...]:
    if signal.side == "SHORT" and signal.mode == "trend":
        bos = signal.bos_reference_ticks
        if bos is None or not bos.is_finite() or not bos > signal.reference_price > 0:
            return ()
        target = fill - reward
        if not 0 < target < fill:
            return ()
        stop_a, stop_b = fill + atr, bos + atr
    elif signal.side == "LONG" and signal.mode == "countertrend":
        if not signal.midpoint.is_finite() or not 0 < fill - atr < fill < signal.midpoint:
            return ()
        stop_a = stop_b = fill - atr
        target = fill + reward
    else:
        return ()
    return tuple(
        plan
        for plan in (
            ExitPlan(signal, "ATR_A", fill, stop_a, target),
            ExitPlan(signal, "ATR_B", fill, stop_b, target),
        )
        if signal.side == "LONG" or plan.stop_ticks > fill
    )

"""Fail-closed pre-trade research risk. This module has no execution capability."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from packages.data.timebase import utc
from packages.strategy_core.loss_windows import LossWindows
from packages.strategy_core.signals import Side


@dataclass(frozen=True)
class Limits:
    quote_max_age: timedelta
    clock_max_skew: timedelta
    spread_to_stop_max: Decimal
    min_net_reward_risk: Decimal
    risk_fraction: Decimal
    exposure_max_lots: Decimal
    daily_loss_max: Decimal
    weekly_loss_max: Decimal


@dataclass(frozen=True)
class Contract:
    price_step: Decimal
    lot_min: Decimal
    lot_max: Decimal
    lot_step: Decimal
    cash_per_price_per_lot: Decimal


@dataclass(frozen=True)
class RiskState:
    now: datetime
    quote_at: datetime | None
    clock_offset: timedelta | None
    connected: bool | None
    session_open: bool | None
    equity_including_floating: Decimal | None
    free_margin: Decimal | None
    existing_lots: Decimal | None
    daily_loss_fraction: Decimal | None
    weekly_loss_fraction: Decimal | None
    cooldown: bool | None

    def with_loss_windows(self, losses: LossWindows) -> "RiskState":
        # UTC research controls cannot stand in for validated venue loss windows.
        if (
            losses.provenance not in ("SYNTHETIC", "VERIFIED_REAL")
            or losses.reason is not None
            or (losses.provenance == "VERIFIED_REAL" and losses.clock_basis != "BROKER_SESSION")
        ):
            return replace(self, daily_loss_fraction=None, weekly_loss_fraction=None)
        return replace(self, daily_loss_fraction=losses.daily, weekly_loss_fraction=losses.weekly)


@dataclass(frozen=True)
class Candidate:
    side: Side
    fill: Decimal
    stop: Decimal
    target: Decimal
    spread: Decimal
    known_cost_per_lot: Decimal
    required_margin_per_lot: Decimal | None


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str
    lots: Decimal | None = None
    stop: Decimal | None = None
    target: Decimal | None = None
    net_reward_risk: Decimal | None = None


def stop_reentry(
    *,
    now: datetime,
    ledger_current: bool,
    last_stop_at: datetime | None,
    minimum_cooldown: timedelta | None,
    manual_review_at: datetime | None,
) -> str:
    """Evaluate one portfolio's prior stop without approving any execution."""
    at = utc(now)
    if not ledger_current:
        return "UNKNOWN_STOP_HISTORY"
    if last_stop_at is None:
        return "NO_PRIOR_STOP"
    stopped = utc(last_stop_at)
    if stopped > at or minimum_cooldown is None or minimum_cooldown <= timedelta():
        return "UNKNOWN_STOP_HISTORY"
    if at - stopped < minimum_cooldown:
        return "COOLDOWN"
    if manual_review_at is None or not stopped < utc(manual_review_at) <= at:
        return "MANUAL_REVIEW_REQUIRED"
    return "RESEARCH_REVIEWED"


def _round_grid(value: Decimal, gap: Decimal, rounding: str) -> Decimal:
    return (value / gap).to_integral_value(rounding=rounding) * gap


def assess(
    candidate: Candidate, state: RiskState, contract: Contract, limits: Limits
) -> RiskDecision:
    equity, margin, exposure = (
        state.equity_including_floating,
        state.free_margin,
        state.existing_lots,
    )
    daily, weekly = state.daily_loss_fraction, state.weekly_loss_fraction
    margin_per_lot = candidate.required_margin_per_lot
    if not (
        state.connected is True
        and state.session_open is True
        and state.cooldown is False
        and state.quote_at is not None
        and state.clock_offset is not None
        and equity is not None
        and margin is not None
        and exposure is not None
        and daily is not None
        and weekly is not None
        and margin_per_lot is not None
    ):
        return RiskDecision(False, "UNKNOWN_OR_UNAVAILABLE")
    positive = (
        contract.price_step,
        contract.lot_min,
        contract.lot_max,
        contract.lot_step,
        contract.cash_per_price_per_lot,
        limits.exposure_max_lots,
        limits.risk_fraction,
        limits.spread_to_stop_max,
        limits.min_net_reward_risk,
        limits.daily_loss_max,
        limits.weekly_loss_max,
        equity,
        candidate.fill,
        candidate.stop,
        candidate.target,
        margin_per_lot,
    )
    nonnegative = (daily, weekly, margin, exposure, candidate.spread, candidate.known_cost_per_lot)
    if not all(value.is_finite() and value > 0 for value in positive) or not all(
        value.is_finite() and value >= 0 for value in nonnegative
    ):
        return RiskDecision(False, "INVALID_RISK_INPUT")
    if (
        contract.lot_max < contract.lot_min
        or limits.risk_fraction > 1
        or limits.quote_max_age <= timedelta()
        or limits.clock_max_skew <= timedelta()
        or candidate.side not in ("LONG", "SHORT")
    ):
        return RiskDecision(False, "INVALID_RISK_CONFIGURATION")
    if not timedelta() <= utc(state.now) - utc(state.quote_at) <= limits.quote_max_age:
        return RiskDecision(False, "STALE_QUOTE")
    if abs(state.clock_offset) > limits.clock_max_skew:
        return RiskDecision(False, "CLOCK_SKEW")
    if weekly >= min(limits.weekly_loss_max, Decimal("0.02")) or daily >= min(
        limits.daily_loss_max, Decimal("0.03")
    ):
        return RiskDecision(False, "LOSS_LIMIT")
    direction = 1 if candidate.side == "LONG" else -1
    # Move the stop and target toward the fill. Recheck economics on the actual grid.
    stop = _round_grid(
        candidate.stop, contract.price_step, ROUND_CEILING if direction == 1 else ROUND_FLOOR
    )
    target = _round_grid(
        candidate.target, contract.price_step, ROUND_FLOOR if direction == 1 else ROUND_CEILING
    )
    distance = direction * (candidate.fill - stop)
    reward = direction * (target - candidate.fill)
    if min(distance, reward) <= 0 or candidate.spread / distance > limits.spread_to_stop_max:
        return RiskDecision(False, "INVALID_BOUNDS_OR_SPREAD")
    loss_per_lot = distance * contract.cash_per_price_per_lot + candidate.known_cost_per_lot
    net_profit = reward * contract.cash_per_price_per_lot - candidate.known_cost_per_lot
    net_rr = net_profit / loss_per_lot
    if net_rr < limits.min_net_reward_risk:
        return RiskDecision(False, "NET_RR")
    requested = min(
        equity * limits.risk_fraction / loss_per_lot,
        contract.lot_max,
        limits.exposure_max_lots - exposure,
    )
    if requested < contract.lot_min:
        return RiskDecision(False, "VOLUME_OR_EXPOSURE")
    lots = contract.lot_min + _round_grid(
        requested - contract.lot_min, contract.lot_step, ROUND_FLOOR
    )
    if lots * margin_per_lot > margin:
        return RiskDecision(False, "MARGIN")
    return RiskDecision(True, "RESEARCH_ELIGIBLE", lots, stop, target, net_rr)

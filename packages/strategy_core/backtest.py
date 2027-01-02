"""Deterministic tick fills and conservative M1 ambiguity for research portfolios."""

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from itertools import chain, pairwise
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.costs import ObservedQuote, Rollover, Scenario, estimate_cost
from packages.strategy_core.signals import (
    FIXED_STOP_PRICE_V1,
    FIXED_TARGET_PRICE_V1,
    ExitPlan,
    FixedPolicy,
    Signal,
    plan_exits,
)
from packages.strategy_core.signals import Portfolio as Portfolio

type ExitReason = Literal["STOP", "TARGET", "OTHER_EXIT", "AMBIGUOUS", "OPEN", "BUSY", "UNFILLED"]
type FillRejection = Literal[
    "ENTRY_EXPIRED",
    "ENTRY_INVALIDATED",
    "ENTRY_DEVIATION",
    "BOS_DISTANCE",
    "VOLUME",
    "MARGIN",
    "STOP_DISTANCE",
    "NO_QUOTE",
    "ATR_UNAVAILABLE",
    "INVALID_EXIT_PLAN",
    "MIN_REWARD_RISK",
    "SIDE_FILTER",
    "SPREAD_LIMIT",
    "HOUR_FILTER",
    "RISK_CAP",
    "SL_COOLDOWN",
    "DAY_CAP",
]


@dataclass(frozen=True)
class ExecutionGeometry:
    raw_stop_ticks: Decimal
    raw_target_ticks: Decimal
    grid_stop_ticks: Decimal
    grid_target_ticks: Decimal
    bos_distance_ticks: Decimal | None
    stop_distance_ticks: Decimal
    target_distance_ticks: Decimal
    planned_reward_risk: Decimal | None
    realized_reward_risk: Decimal | None = None


@dataclass(frozen=True)
class LiquidationPath:
    """Net cash change if closed at the executable side, including exit costs."""

    high: Decimal
    low: Decimal
    max_drawdown: Decimal
    last: Decimal


@dataclass(frozen=True)
class ReplayTrade:
    breakout_id: str
    portfolio: Portfolio
    reason: ExitReason
    entry_at: datetime | None = None
    exit_at: datetime | None = None
    fill_ticks: Decimal | None = None
    exit_ticks: Decimal | None = None
    net_r: Decimal | None = None
    net_cash: Decimal | None = None
    total_cost_cash: Decimal | None = None
    mfe_ticks: Decimal | None = None
    mae_ticks: Decimal | None = None
    filled_lots: Decimal | None = None
    rejection: FillRejection | None = None
    initial_risk_cash: Decimal | None = None
    stop_ticks: Decimal | None = None
    target_ticks: Decimal | None = None
    gross_cash: Decimal | None = None
    spread_cash: Decimal | None = None
    commission_cash: Decimal | None = None
    slippage_cash: Decimal | None = None
    swap_cash_delta: Decimal | None = None
    geometry: ExecutionGeometry | None = None
    liquidation: LiquidationPath | None = None


@dataclass(frozen=True)
class MinuteQuote:
    opened_at: datetime
    available_at: datetime
    open_bid: int
    high_bid: int
    low_bid: int
    spread_ticks: int

    def __post_init__(self) -> None:
        opened, available = utc(self.opened_at), utc(self.available_at)
        if (
            opened >= available
            or self.spread_ticks < 0
            or not self.low_bid <= self.open_bid <= self.high_bid
        ):
            raise ValueError("Invalid minute quote")
        object.__setattr__(self, "opened_at", opened)
        object.__setattr__(self, "available_at", available)


@dataclass(frozen=True)
class MinuteResolution:
    reason: ExitReason
    available_at: datetime | None
    executable_ticks: Decimal | None
    requires_tick: bool


@dataclass(frozen=True)
class SimulatedVenue:
    """Explicit parameters for one replay. A venue snapshot is never inferred."""

    min_lots: Decimal
    max_lots: Decimal
    lot_step: Decimal
    margin_per_lot: Decimal
    free_margin: Decimal
    stop_distance_ticks: int
    freeze_distance_ticks: int = 0

    def __post_init__(self) -> None:
        positive = (self.min_lots, self.max_lots, self.lot_step, self.margin_per_lot)
        if (
            not all(item.is_finite() and item > 0 for item in positive)
            or self.min_lots > self.max_lots
            or not self.free_margin.is_finite()
            or self.free_margin < 0
            or type(self.stop_distance_ticks) is not int
            or self.stop_distance_ticks < 0
            or type(self.freeze_distance_ticks) is not int
            or self.freeze_distance_ticks < 0
        ):
            raise ValueError("Invalid research venue snapshot")

    def volume(self, requested: Decimal) -> Decimal | FillRejection:
        if not self.min_lots <= requested <= self.max_lots:
            return "VOLUME"
        # Round down from the first tradable size to avoid increasing exposure.
        steps = ((requested - self.min_lots) / self.lot_step).to_integral_value(
            rounding=ROUND_FLOOR
        )
        lots = self.min_lots + steps * self.lot_step
        return "MARGIN" if lots * self.margin_per_lot > self.free_margin else lots


@dataclass(frozen=True)
class ResearchAccount:
    tick_size: Decimal
    tick_value_per_lot: Decimal
    lots: Decimal
    risk_cash: Decimal
    max_entry_ticks: Decimal
    venue: SimulatedVenue | None = None
    r_basis: Literal["ACCOUNT", "INITIAL_STOP"] = "ACCOUNT"
    max_bos_ticks: int | None = None

    def __post_init__(self) -> None:
        if (
            not all(
                item.is_finite() and item > 0
                for item in (self.tick_size, self.tick_value_per_lot, self.lots, self.risk_cash)
            )
            or self.r_basis not in ("ACCOUNT", "INITIAL_STOP")
            or (self.max_bos_ticks is not None and self.max_bos_ticks < 0)
            or not self.max_entry_ticks.is_finite()
            or self.max_entry_ticks < 0
        ):
            raise ValueError("Research account sizing must be explicit and finite")


@dataclass(frozen=True)
class RolloverEvent:
    available_at: datetime
    long: Rollover
    short: Rollover

    def __post_init__(self) -> None:
        object.__setattr__(self, "available_at", utc(self.available_at))


def _fill(
    side: str, opening: bool, quote: ObservedQuote, scenario: Scenario, *, slippage: bool = True
) -> Decimal:
    buy = (side == "LONG") == opening
    center = Decimal(quote.ask_ticks + quote.bid_ticks) / 2
    half_spread = Decimal(quote.ask_ticks - quote.bid_ticks) * scenario.spread_multiplier / 2
    slip = (
        (scenario.entry_slippage_ticks if opening else scenario.exit_slippage_ticks)
        if slippage
        else 0
    )
    return center + half_spread + slip if buy else center - half_spread - slip


def _exit(
    plan: ExitPlan,
    entry: ObservedQuote,
    future: Iterable[ObservedQuote],
    scenario: Scenario,
    account: ResearchAccount,
    lots: Decimal,
    rollovers: tuple[RolloverEvent, ...],
    exit_after: datetime | None = None,
) -> ReplayTrade:
    orientation = 1 if plan.signal.side == "LONG" else -1
    initial_risk = abs(plan.fill_ticks - plan.stop_ticks) * account.tick_value_per_lot * lots
    favorable = adverse = Decimal(0)
    peak = trough = drawdown = mark = Decimal(0)
    charges = lots * (scenario.entry_commission_per_lot + scenario.exit_commission_per_lot)
    swaps = sorted(
        (
            (event.available_at, event.long if orientation == 1 else event.short)
            for event in rollovers
            if event.available_at > entry.available_at
        ),
        key=lambda pair: pair[0],
    )
    cursor = 0

    def path() -> LiquidationPath | None:
        return (
            LiquidationPath(peak, trough, drawdown, mark)
            if account.r_basis == "INITIAL_STOP"
            else None
        )

    # A position is exposed to the opposite side of the opening quote immediately.
    for quote in chain((entry,), future):
        trigger = _fill(plan.signal.side, False, quote, scenario, slippage=False)
        executable = _fill(plan.signal.side, False, quote, scenario)
        price = executable
        if account.venue is not None:
            price = price.to_integral_value(
                rounding=ROUND_FLOOR if orientation == 1 else ROUND_CEILING
            )
        movement = orientation * (price - plan.fill_ticks)
        favorable, adverse = max(favorable, movement), min(adverse, movement)
        if account.r_basis == "INITIAL_STOP":
            while cursor < len(swaps) and swaps[cursor][0] <= quote.available_at:
                roll = swaps[cursor][1]
                charges -= lots * roll.rate_per_lot_cash * roll.multiplier
                cursor += 1
            mark = movement * account.tick_value_per_lot * lots - charges
            peak = max(peak, mark)
            trough = min(trough, mark)
            drawdown = max(drawdown, peak - mark)
        reason: ExitReason
        if orientation * (trigger - plan.stop_ticks) <= 0:
            reason = "STOP"
        elif orientation * (trigger - plan.target_ticks) >= 0:
            reason = "TARGET"
        elif exit_after is not None and quote.available_at > exit_after:
            reason = "OTHER_EXIT"
        else:
            continue
        cost = estimate_cost(
            scenario=scenario,
            side=plan.signal.side,
            signal_available_at=plan.signal.available_at,
            entry=entry,
            exit_quote=quote,
            tick_value_per_lot=account.tick_value_per_lot,
            lots=lots,
            risk_cash=account.risk_cash,
            rollovers=tuple(
                item.long if orientation == 1 else item.short
                for item in rollovers
                if entry.available_at < item.available_at <= quote.available_at
            ),
        )
        entry_without_grid = _fill(plan.signal.side, True, entry, scenario)
        grid_cost = (
            orientation
            * (executable - price + plan.fill_ticks - entry_without_grid)
            * account.tick_value_per_lot
            * lots
        )
        r_cash = initial_risk if account.r_basis == "INITIAL_STOP" else account.risk_cash
        return ReplayTrade(
            plan.signal.breakout_id,
            plan.portfolio,
            reason,
            entry.available_at,
            quote.available_at,
            plan.fill_ticks,
            price,
            net_r=(cost.net_cash - grid_cost) / r_cash if r_cash > 0 else None,
            net_cash=cost.net_cash - grid_cost,
            total_cost_cash=cost.total_cost_cash + grid_cost,
            mfe_ticks=favorable,
            mae_ticks=-adverse,
            filled_lots=lots,
            initial_risk_cash=initial_risk,
            stop_ticks=plan.stop_ticks,
            target_ticks=plan.target_ticks,
            gross_cash=cost.net_cash + cost.total_cost_cash,
            spread_cash=cost.spread_cash,
            commission_cash=cost.commission_cash,
            slippage_cash=cost.slippage_cash + grid_cost,
            swap_cash_delta=cost.swap_cash_delta,
            liquidation=path(),
        )
    return ReplayTrade(
        plan.signal.breakout_id,
        plan.portfolio,
        "OPEN",
        entry.available_at,
        fill_ticks=plan.fill_ticks,
        mfe_ticks=favorable,
        mae_ticks=-adverse,
        filled_lots=lots,
        initial_risk_cash=initial_risk,
        stop_ticks=plan.stop_ticks,
        target_ticks=plan.target_ticks,
        liquidation=path(),
    )


def grid_plan(plan: ExitPlan) -> ExitPlan:
    """Research normalization toward the fill. Prices here are in units of one tick."""
    long = plan.signal.side == "LONG"
    stop = plan.stop_ticks.to_integral_value(rounding=ROUND_CEILING if long else ROUND_FLOOR)
    target = plan.target_ticks.to_integral_value(rounding=ROUND_FLOOR if long else ROUND_CEILING)
    return replace(plan, stop_ticks=stop, target_ticks=target)


def _valid_protection(plan: ExitPlan, exit_side: Decimal, minimum_ticks: int) -> bool:
    side = 1 if plan.signal.side == "LONG" else -1
    return (
        side * (exit_side - plan.stop_ticks) >= minimum_ticks
        and side * (plan.target_ticks - exit_side) >= minimum_ticks
        and side * (plan.target_ticks - plan.fill_ticks) > 0
        and side * (plan.fill_ticks - plan.stop_ticks) > 0
    )


def replacement_constraint(
    plan: ExitPlan, proposed: ExitPlan, executable_ticks: Decimal, venue: SimulatedVenue
) -> Literal["FREEZE_DISTANCE", "STOP_DISTANCE"] | None:
    """Simulated protection amendment only. Freeze never suppresses a triggered exit."""
    if plan.signal != proposed.signal or plan.portfolio != proposed.portfolio:
        raise ValueError("A protection amendment must preserve position identity")
    for previous, candidate in (
        (plan.stop_ticks, proposed.stop_ticks),
        (plan.target_ticks, proposed.target_ticks),
    ):
        if previous != candidate and abs(executable_ticks - previous) < venue.freeze_distance_ticks:
            return "FREEZE_DISTANCE"
    return (
        None
        if _valid_protection(grid_plan(proposed), executable_ticks, venue.stop_distance_ticks)
        else "STOP_DISTANCE"
    )


def _geometry(plan: ExitPlan, levels: ExitPlan) -> ExecutionGeometry:
    normalized = grid_plan(plan)
    orientation = 1 if plan.signal.side == "LONG" else -1
    stop = orientation * (levels.fill_ticks - levels.stop_ticks)
    target = orientation * (levels.target_ticks - levels.fill_ticks)
    bos = plan.signal.bos_reference_ticks
    return ExecutionGeometry(
        plan.stop_ticks,
        plan.target_ticks,
        normalized.stop_ticks,
        normalized.target_ticks,
        abs(plan.fill_ticks - bos) if bos is not None else None,
        stop,
        target,
        target / stop if stop > 0 and target > 0 else None,
    )


@dataclass(frozen=True)
class StudyLimits:
    side: Literal["BOTH", "SHORT", "LONG"] = "BOTH"
    max_spread: int | None = None
    start_utc: int = 0
    end_utc: int = 24
    max_initial_risk_pct: Decimal | None = None
    after_stop_minutes: int = 0
    daily_trades: int | None = None
    atr_factors: tuple[Decimal, Decimal] = (Decimal(1), Decimal(2))


def tick_backtest(
    signals: tuple[Signal, ...],
    quotes: Sequence[ObservedQuote],
    *,
    scenario: Scenario,
    account: ResearchAccount,
    pip_size: Decimal | None,
    entry_atr_ticks: dict[str, Decimal],
    atr_reward_multiple: Decimal | None,
    rollovers: tuple[RolloverEvent, ...],
    observed_through: datetime | None = None,
    rule_exits: dict[str, datetime] | None = None,
    fixed_policy: FixedPolicy = "LEGACY_SYNTHETIC",
    fixed_distances: tuple[Decimal, Decimal] = (FIXED_STOP_PRICE_V1, FIXED_TARGET_PRICE_V1),
    fixed_spread_ticks: int | None = None,
    limits: StudyLimits = StudyLimits(),
    normalize_levels: bool = False,
    min_reward_risk: Decimal | None = None,
    audit_geometry: bool = False,
    cancel_pending_on_rule_exit: bool = False,
) -> tuple[ReplayTrade, ...]:
    """Run separate portfolios with gross executable excursions through each observed exit."""
    if any(left.available_at > right.available_at for left, right in pairwise(signals)) or any(
        left.available_at > right.available_at for left, right in pairwise(quotes)
    ):
        raise ValueError("Research input tape is not ordered by availability")
    if min_reward_risk is not None and (not min_reward_risk.is_finite() or min_reward_risk <= 0):
        raise ValueError("The research reward-to-risk threshold must be positive and finite")
    if fixed_spread_ticks is not None and fixed_spread_ticks < 0:
        raise ValueError("Negative scenario spread")
    if len({signal.breakout_id for signal in signals}) != len(signals):
        raise ValueError("Signal tape contains duplicate breakout identities")
    exits = {key: utc(value) for key, value in (rule_exits or {}).items()}
    starts = {s.breakout_id: s.available_at for s in signals}
    if any(key not in starts or stamp <= starts[key] for key, stamp in exits.items()):
        raise ValueError("Invalid rule exit availability")
    last = quotes[-1].available_at if quotes else None
    horizon = utc(observed_through) if observed_through is not None else last
    if last is not None and horizon is not None and last > horizon:
        raise ValueError("Quote tape extends beyond the replay horizon")
    venue = account.venue
    lots = account.lots if venue is None else venue.volume(account.lots)
    closed: dict[Portfolio, datetime | None] = {}
    results: list[ReplayTrade] = []
    reopen: dict[Portfolio, datetime] = {}
    daily: dict[tuple[Portfolio, int], int] = {}
    owner_study = fixed_policy != "LEGACY_SYNTHETIC" and atr_reward_multiple == Decimal(2)
    owner_portfolios: tuple[Portfolio, ...] = ("FIXED", "ATR_A", "ATR_B")

    def executable_quote(index: int) -> ObservedQuote:
        quote = quotes[index]
        if fixed_spread_ticks is None:
            return quote
        return ObservedQuote(
            quote.available_at, quote.bid_ticks, quote.bid_ticks + fixed_spread_ticks
        )

    for signal in signals:
        index = bisect_left(
            quotes, signal.available_at + scenario.entry_delay, key=lambda quote: quote.available_at
        )
        deadline = (
            signal.available_at + scenario.entry_window
            if scenario.entry_window is not None
            else None
        )
        entry = executable_quote(index) if index < len(quotes) else None
        expired = (
            deadline is not None
            and horizon is not None
            and horizon >= deadline
            and (entry is None or entry.available_at > deadline)
        )
        invalidation = exits.get(signal.breakout_id)
        invalidated = (
            cancel_pending_on_rule_exit
            and invalidation is not None
            and horizon is not None
            and invalidation <= horizon
            and (deadline is None or invalidation <= deadline)
            and (entry is None or invalidation <= entry.available_at)
        )
        if entry is None and not expired and not invalidated:
            if owner_study:
                results.extend(
                    ReplayTrade(signal.breakout_id, name, "UNFILLED", rejection="NO_QUOTE")
                    for name in owner_portfolios
                )
            continue
        fill = (
            signal.reference_price
            if expired or invalidated or entry is None
            else _fill(signal.side, True, entry, scenario)
        )
        if venue is not None:
            fill = fill.to_integral_value(
                rounding=ROUND_CEILING if signal.side == "LONG" else ROUND_FLOOR
            )
        variants = plan_exits(
            signal,
            fill,
            tick_size=account.tick_size,
            pip_size=pip_size,
            atr_ticks=entry_atr_ticks.get(signal.breakout_id),
            atr_reward_multiple=atr_reward_multiple,
            fixed_policy=fixed_policy,
            fixed_distances=fixed_distances,
            research_atr=limits.atr_factors,
        )
        plans = {plan.portfolio: plan for plan in variants}
        for portfolio in owner_portfolios if owner_study else tuple(plans):
            if expired or invalidated or entry is None:
                results.append(
                    ReplayTrade(
                        signal.breakout_id,
                        portfolio,
                        "UNFILLED",
                        rejection="ENTRY_INVALIDATED" if invalidated else "ENTRY_EXPIRED",
                    )
                )
                continue
            plan = plans.get(portfolio)
            levels = (
                grid_plan(plan)
                if plan is not None and (normalize_levels or venue is not None)
                else plan
            )
            geometry = _geometry(plan, levels) if plan and levels else None
            until = closed.get(portfolio)
            if portfolio in closed and (until is None or entry.available_at <= until):
                results.append(
                    ReplayTrade(
                        signal.breakout_id,
                        portfolio,
                        "BUSY",
                        geometry=geometry if audit_geometry else None,
                    )
                )
                continue
            now = utc(entry.available_at)
            day = (portfolio, now.toordinal())
            blocked: FillRejection | None = None
            if limits.side not in ("BOTH", signal.side):
                blocked = "SIDE_FILTER"
            elif not limits.start_utc <= now.hour < limits.end_utc:
                blocked = "HOUR_FILTER"
            elif (
                limits.max_spread is not None
                and entry.ask_ticks - entry.bid_ticks > limits.max_spread
            ):
                blocked = "SPREAD_LIMIT"
            elif portfolio in reopen and now < reopen[portfolio]:
                blocked = "SL_COOLDOWN"
            elif limits.daily_trades is not None and daily.get(day, 0) >= limits.daily_trades:
                blocked = "DAY_CAP"
            if blocked:
                results.append(
                    ReplayTrade(signal.breakout_id, portfolio, "UNFILLED", rejection=blocked)
                )
                continue
            if plan is None or levels is None:
                missing = portfolio != "FIXED" and signal.breakout_id not in entry_atr_ticks
                results.append(
                    ReplayTrade(
                        signal.breakout_id,
                        portfolio,
                        "UNFILLED",
                        rejection="ATR_UNAVAILABLE" if missing else "INVALID_EXIT_PLAN",
                    )
                )
                continue
            # Compare protection to the immediately executable Bid (long) or Ask (short).
            exit_side = _fill(signal.side, False, entry, scenario, slippage=False)
            valid = venue is None or _valid_protection(levels, exit_side, venue.stop_distance_ticks)
            if fixed_policy != "LEGACY_SYNTHETIC":
                valid = valid and all(
                    candidate.stop_ticks < exit_side < candidate.target_ticks
                    if plan.signal.side == "LONG"
                    else candidate.target_ticks < exit_side < candidate.stop_ticks
                    for candidate in (plan, levels)
                )
            if abs(fill - signal.reference_price) > account.max_entry_ticks:
                result = ReplayTrade(
                    signal.breakout_id, plan.portfolio, "UNFILLED", rejection="ENTRY_DEVIATION"
                )
            elif account.max_bos_ticks is not None and (
                geometry is None
                or geometry.bos_distance_ticks is None
                or geometry.bos_distance_ticks > account.max_bos_ticks
            ):
                result = ReplayTrade(
                    signal.breakout_id, plan.portfolio, "UNFILLED", rejection="BOS_DISTANCE"
                )
            elif isinstance(lots, str):
                result = ReplayTrade(signal.breakout_id, plan.portfolio, "UNFILLED", rejection=lots)
            elif (
                limits.max_initial_risk_pct is not None
                and abs(levels.fill_ticks - levels.stop_ticks)
                * lots
                * account.tick_value_per_lot
                * 100
                > account.risk_cash * limits.max_initial_risk_pct
            ):
                result = ReplayTrade(
                    signal.breakout_id, portfolio, "UNFILLED", rejection="RISK_CAP"
                )
            elif not valid:
                result = ReplayTrade(
                    signal.breakout_id, plan.portfolio, "UNFILLED", rejection="STOP_DISTANCE"
                )
            elif min_reward_risk is not None and (
                geometry is None
                or geometry.planned_reward_risk is None
                or geometry.planned_reward_risk < min_reward_risk
            ):
                result = ReplayTrade(
                    signal.breakout_id, plan.portfolio, "UNFILLED", rejection="MIN_REWARD_RISK"
                )
            else:
                result = _exit(
                    levels,
                    entry,
                    (executable_quote(position) for position in range(index + 1, len(quotes))),
                    scenario,
                    account,
                    lots,
                    rollovers,
                    exits.get(signal.breakout_id),
                )
                closed[plan.portfolio] = result.exit_at
                daily[day] = daily.get(day, 0) + 1
                if result.exit_at is not None and result.reason == "STOP":
                    reopen[portfolio] = result.exit_at + timedelta(
                        minutes=limits.after_stop_minutes
                    )
            if audit_geometry and geometry is not None:
                realized = (
                    result.net_cash / result.initial_risk_cash
                    if result.net_cash is not None and result.initial_risk_cash
                    else None
                )
                result = replace(result, geometry=replace(geometry, realized_reward_risk=realized))
            results.append(result)
    return tuple(results)


def m1_first_touch(
    plan: ExitPlan,
    *,
    open_bid: int,
    high_bid: int,
    low_bid: int,
    spread_ticks: int,
) -> ExitReason:
    """A same-candle double touch is ambiguous after the opening quote."""
    if spread_ticks < 0 or not low_bid <= open_bid <= high_bid:
        raise ValueError("Invalid M1 quote")
    long = plan.signal.side == "LONG"
    shift = 0 if long else spread_ticks
    opening, high, low = open_bid + shift, high_bid + shift, low_bid + shift
    if (long and opening <= plan.stop_ticks) or (not long and opening >= plan.stop_ticks):
        return "STOP"
    if (long and opening >= plan.target_ticks) or (not long and opening <= plan.target_ticks):
        return "TARGET"
    stop = low <= plan.stop_ticks if long else high >= plan.stop_ticks
    target = high >= plan.target_ticks if long else low <= plan.target_ticks
    if stop and target:
        return "AMBIGUOUS"
    return "STOP" if stop else "TARGET" if target else "OPEN"


def first_eligible_minute(
    bars: tuple[MinuteQuote, ...], signal_at: datetime, delay: timedelta
) -> MinuteQuote | None:
    if delay < timedelta():
        raise ValueError("Minute fill delay must be nonnegative")
    threshold = utc(signal_at) + delay
    if any(left.opened_at >= right.opened_at for left, right in zip(bars, bars[1:], strict=False)):
        raise ValueError("Minute quotes must be ordered with unique starts")
    return next((bar for bar in bars if bar.opened_at >= threshold), None)


def resolve_minutes(
    plan: ExitPlan, bars: tuple[MinuteQuote, ...], *, entry_at: datetime
) -> MinuteResolution:
    """Conservative first touch. An ambiguous minute is referred to an earlier tick tier."""
    for bar in bars:
        if bar.opened_at < utc(entry_at):
            continue
        reason = m1_first_touch(
            plan,
            open_bid=bar.open_bid,
            high_bid=bar.high_bid,
            low_bid=bar.low_bid,
            spread_ticks=bar.spread_ticks,
        )
        if reason == "AMBIGUOUS":
            return MinuteResolution(reason, bar.available_at, None, True)
        if reason == "OPEN":
            continue
        opening = Decimal(bar.open_bid + (bar.spread_ticks if plan.signal.side == "SHORT" else 0))
        at_open = m1_first_touch(
            plan,
            open_bid=bar.open_bid,
            high_bid=bar.open_bid,
            low_bid=bar.open_bid,
            spread_ticks=bar.spread_ticks,
        )
        price = (
            opening
            if at_open != "OPEN"
            else plan.stop_ticks
            if reason == "STOP"
            else plan.target_ticks
        )
        return MinuteResolution(reason, bar.available_at, price, False)
    return MinuteResolution("OPEN", None, None, False)

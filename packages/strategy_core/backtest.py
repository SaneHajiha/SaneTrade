"""Deterministic tick fills and conservative M1 ambiguity for research portfolios."""

from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.costs import ObservedQuote, Rollover, Scenario, estimate_cost
from packages.strategy_core.signals import ExitPlan, Signal, plan_exits

type Portfolio = Literal["FIXED", "ATR"]
type ExitReason = Literal["STOP", "TARGET", "OTHER_EXIT", "AMBIGUOUS", "OPEN", "BUSY", "UNFILLED"]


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
class ResearchAccount:
    tick_size: Decimal
    tick_value_per_lot: Decimal
    lots: Decimal
    risk_cash: Decimal
    max_entry_ticks: Decimal

    def __post_init__(self) -> None:
        if (
            not all(
                item.is_finite() and item > 0
                for item in (self.tick_size, self.tick_value_per_lot, self.lots, self.risk_cash)
            )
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
    rollovers: tuple[RolloverEvent, ...],
) -> ReplayTrade:
    orientation = 1 if plan.signal.side == "LONG" else -1
    initial = orientation * (_fill(plan.signal.side, False, entry, scenario) - plan.fill_ticks)
    favorable, adverse = max(Decimal(0), initial), min(Decimal(0), initial)
    for quote in future:
        trigger = _fill(plan.signal.side, False, quote, scenario, slippage=False)
        movement = orientation * (trigger - plan.fill_ticks) - scenario.exit_slippage_ticks
        favorable, adverse = max(favorable, movement), min(adverse, movement)
        reason: ExitReason
        if orientation * (trigger - plan.stop_ticks) <= 0:
            reason = "STOP"
        elif orientation * (trigger - plan.target_ticks) >= 0:
            reason = "TARGET"
        else:
            continue
        price = _fill(plan.signal.side, False, quote, scenario)
        cost = estimate_cost(
            scenario=scenario,
            side=plan.signal.side,
            signal_available_at=plan.signal.available_at,
            entry=entry,
            exit_quote=quote,
            tick_value_per_lot=account.tick_value_per_lot,
            lots=account.lots,
            risk_cash=account.risk_cash,
            rollovers=tuple(
                item.long if orientation == 1 else item.short
                for item in rollovers
                if entry.available_at < item.available_at <= quote.available_at
            ),
        )
        return ReplayTrade(
            plan.signal.breakout_id,
            plan.portfolio,
            reason,
            entry.available_at,
            quote.available_at,
            plan.fill_ticks,
            price,
            net_r=cost.net_r,
            net_cash=cost.net_cash,
            total_cost_cash=cost.total_cost_cash,
            mfe_ticks=favorable,
            mae_ticks=-adverse,
        )
    return ReplayTrade(
        plan.signal.breakout_id,
        plan.portfolio,
        "OPEN",
        entry.available_at,
        fill_ticks=plan.fill_ticks,
        mfe_ticks=favorable,
        mae_ticks=-adverse,
    )


def tick_backtest(
    signals: tuple[Signal, ...],
    quotes: tuple[ObservedQuote, ...],
    *,
    scenario: Scenario,
    account: ResearchAccount,
    pip_size: Decimal | None,
    entry_atr_ticks: dict[str, Decimal],
    atr_reward_multiple: Decimal | None,
    rollovers: tuple[RolloverEvent, ...],
) -> tuple[ReplayTrade, ...]:
    """Run separate portfolios with gross executable excursions through each observed exit."""
    for tape in (
        tuple(signal.available_at for signal in signals),
        tuple(quote.available_at for quote in quotes),
    ):
        if any(left > right for left, right in zip(tape, tape[1:], strict=False)):
            raise ValueError("Research input tape is not ordered by availability")
    if len({signal.breakout_id for signal in signals}) != len(signals):
        raise ValueError("Signal tape contains duplicate breakout identities")
    times = tuple(quote.available_at for quote in quotes)
    closed: dict[Portfolio, datetime | None] = {}
    results: list[ReplayTrade] = []
    for signal in signals:
        index = bisect_left(times, signal.available_at + scenario.entry_delay)
        if index >= len(quotes):
            continue
        entry = quotes[index]
        fill = _fill(signal.side, True, entry, scenario)
        variants = plan_exits(
            signal,
            fill,
            tick_size=account.tick_size,
            pip_size=pip_size,
            atr_ticks=entry_atr_ticks.get(signal.breakout_id),
            atr_reward_multiple=atr_reward_multiple,
        )
        for plan in variants:
            until = closed.get(plan.portfolio)
            if plan.portfolio in closed and (until is None or entry.available_at <= until):
                result = ReplayTrade(signal.breakout_id, plan.portfolio, "BUSY")
            elif abs(fill - signal.reference_price) > account.max_entry_ticks:
                result = ReplayTrade(signal.breakout_id, plan.portfolio, "UNFILLED")
            else:
                result = _exit(
                    plan,
                    entry,
                    (quotes[position] for position in range(index + 1, len(quotes))),
                    scenario,
                    account,
                    rollovers,
                )
                closed[plan.portfolio] = result.exit_at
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

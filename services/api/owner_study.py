"""Bounded, reproducible execution of the owner candidate through the research queue."""

import hashlib
import random
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from packages.data.timebase import EventTimes
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.backtest import ReplayTrade, ResearchAccount
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.owner_portfolios import (
    OwnerReplayFeed,
    Variant,
    replay_owner_portfolios,
)
from packages.strategy_core.owner_research_signals import ClosedCandle, ObservedBreak, fixed_short
from packages.strategy_core.signals import Signal
from packages.strategy_core.structure import BoxVersion

TICK_SIZE = Decimal("0.01")


class OwnerStudy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date = Field(ge=date(2000, 1, 1), le=date(2090, 1, 1))
    broker: Literal["xChief"] = "xChief"
    account: Literal["XCHIEF_DEMO_SCENARIO"] = "XCHIEF_DEMO_SCENARIO"
    symbol: Literal["XAUUSD.p"] = "XAUUSD.p"
    timeframe: Literal["H4"] = "H4"
    currency: Literal["USD"] = "USD"
    capital: Decimal = Field(gt=0, le=10_000_000, decimal_places=2)
    lots: Decimal = Field(
        default=Decimal("0.01"), ge=Decimal("0.01"), le=Decimal("0.1"), decimal_places=2
    )
    spread_ticks: int = Field(strict=True, ge=0, le=50)
    commission_per_lot_side: Decimal = Field(ge=0, le=100, decimal_places=2)
    slippage_ticks: int = Field(strict=True, ge=0, le=20)
    smoothing: Literal["sma_tr", "wilder"]


class SettledBalance(BaseModel):
    at: datetime
    balance: Decimal
    drawdown: Decimal


class PortfolioSummary(BaseModel):
    variant: Variant
    opportunities: int
    busy: int
    settled: int
    longs: int
    shorts: int
    wins: int
    losses: int
    win_rate: Decimal | None
    gross_profit: Decimal | None
    gross_pnl: Decimal | None
    net_profit: Decimal | None
    initial_capital: Decimal | None = None
    settled_balance: Decimal | None = None
    best_trade: Decimal | None = None
    worst_trade: Decimal | None = None
    profit_factor: Decimal | None
    expectancy: Decimal | None
    mean_profit: Decimal | None
    mean_loss: Decimal | None
    realized_rr: Decimal | None
    longest_winning_streak: int
    longest_losing_streak: int
    max_realized_drawdown: Decimal | None
    max_liquidation_drawdown: Decimal | None = None
    final_liquidation_equity: Decimal | None = None
    total_cost: Decimal | None
    cost_components: dict[str, Decimal | None]
    mean_mfe_ticks: Decimal | None
    mean_mae_ticks: Decimal | None
    mean_holding_seconds: Decimal | None
    settled_periods: dict[str, dict[str, Decimal]]
    unavailable: dict[str, str]
    balance: tuple[SettledBalance, ...]
    trades: tuple[ReplayTrade, ...]


class OwnerStudyReport(BaseModel):
    strategy_id: UUID
    parameters: OwnerStudy
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"
    costs: Literal["HYPOTHETICAL"] = "HYPOTHETICAL"
    policy: Literal["OWNER_1C_2C_RESEARCH"] = "OWNER_1C_2C_RESEARCH"
    source_sha256: str
    portfolios: list[PortfolioSummary]
    unavailable: dict[str, str]


def _candle(opened: datetime, close: int, width: int) -> ClosedCandle:
    end = opened + timedelta(hours=4)
    return ClosedCandle(
        "H4",
        opened,
        EventTimes(end, end, end),
        ClosedRange(Decimal(close + width), Decimal(close - width), Decimal(close)),
    )


def _fixture(params: OwnerStudy, seed: int) -> tuple[OwnerReplayFeed, tuple[Signal, ...]]:
    start = datetime.combine(params.start, time(), UTC)
    rng = random.Random(seed)  # noqa: S311 - reproducible synthetic price fixture
    bars = tuple(
        _candle(start + timedelta(hours=4 * i), 340000 + rng.randrange(-18, 19), 60)
        for i in range(15)
    )
    box = BoxVersion(1, "DOWN", 340000, 341000, Decimal(340500), None, start, 0)
    decisions: list[Signal] = []
    quotes: list[ObservedQuote] = []
    for index, direction in enumerate((1, -1, 1, -1, 1, 1)):
        opened = start + timedelta(hours=4 * (15 + index))
        fill = 339975 - rng.randrange(0, 10)
        candle = _candle(opened, fill, 60)
        bars += (candle,)
        at = candle.times.available_at
        bos = ObservedBreak(candle, Decimal(340000))
        signal = fixed_short(f"synthetic-{index + 1}", bos, box, as_of=at)
        if signal is None:
            raise RuntimeError("The synthetic tape violated the owner BOS condition")
        decisions.append(signal)
        quotes.append(ObservedQuote(at + timedelta(seconds=1), fill, fill + params.spread_ticks))
        move = direction * (300 + rng.randrange(0, 60))
        quote = fill - move
        quotes.append(ObservedQuote(at + timedelta(minutes=5), quote, quote + params.spread_ticks))
    identity = hashlib.sha256(
        f"owner-sample-v1:{seed}:{params.model_dump_json()}".encode()
    ).hexdigest()
    return OwnerReplayFeed(
        "xChief", "SYNTHETIC", identity, True, False, bars, tuple(quotes), ()
    ), tuple(decisions)


def summarize_portfolio(
    variant: Variant,
    ledger: tuple[ReplayTrade, ...],
    capital: Decimal,
    sides: dict[str, Literal["LONG", "SHORT"]] | None = None,
) -> PortfolioSummary:
    closed = sorted(
        (trade for trade in ledger if trade.exit_at is not None and trade.net_cash is not None),
        key=lambda trade: trade.exit_at or datetime.min.replace(tzinfo=UTC),
    )
    nets = [trade.net_cash for trade in closed if trade.net_cash is not None]
    wins = [value for value in nets if value > 0]
    losses = [value for value in nets if value < 0]
    gross = [trade.gross_cash for trade in closed if trade.gross_cash is not None]
    longest_wins = longest_losses = gain = loss = 0
    for value in nets:
        gain = gain + 1 if value > 0 else 0
        loss = loss + 1 if value < 0 else 0
        longest_wins = max(longest_wins, gain)
        longest_losses = max(longest_losses, loss)
    balance = high = capital
    curve = []
    periods: dict[str, dict[str, Decimal]] = {
        "year": {},
        "month": {},
        "week": {},
        "day": {},
        "hour_utc": {},
    }
    for trade in closed:
        if trade.exit_at is not None and trade.net_cash is not None:
            balance += trade.net_cash
            high = max(high, balance)
            curve.append(SettledBalance(at=trade.exit_at, balance=balance, drawdown=high - balance))
            label = trade.exit_at.isoformat()
            year, week, _ = trade.exit_at.isocalendar()
            for key, period in (
                ("year", label[:4]),
                ("month", label[:7]),
                ("week", f"{year}-W{week:02d}"),
                ("day", label[:10]),
                ("hour_utc", label[:13]),
            ):
                bucket = periods[key]
                bucket[period] = bucket.get(period, Decimal(0)) + trade.net_cash
    holds = [
        Decimal(str((trade.exit_at - trade.entry_at).total_seconds()))
        for trade in closed
        if trade.exit_at is not None and trade.entry_at is not None
    ]
    long_count = sum(sides.get(row.breakout_id) == "LONG" for row in closed) if sides else 0
    # The ledger is serial within a portfolio. Never combine peaks of different books.
    equity = peak = capital
    floating_dd: Decimal | None = None
    for position in ledger:
        path = position.liquidation
        if path is not None:
            floating_dd = max(
                floating_dd or Decimal(0), peak - equity - path.low, path.max_drawdown
            )
            peak = max(peak, equity + path.high)
            equity += path.last
    return PortfolioSummary(
        max_liquidation_drawdown=floating_dd,
        final_liquidation_equity=equity if floating_dd is not None else None,
        variant=variant,
        opportunities=len(ledger),
        busy=sum(t.reason == "BUSY" for t in ledger),
        settled=len(nets),
        longs=long_count,
        shorts=len(nets) - long_count,
        wins=len(wins),
        losses=len(losses),
        win_rate=Decimal(len(wins)) / len(nets) if nets else None,
        gross_profit=sum((value for value in gross if value > 0), Decimal(0)) if gross else None,
        gross_pnl=sum(gross, Decimal(0)) if gross else None,
        net_profit=sum(nets, Decimal(0)) if nets else None,
        initial_capital=capital,
        settled_balance=balance,
        best_trade=max(nets, default=None),
        worst_trade=min(nets, default=None),
        profit_factor=-sum(wins, Decimal(0)) / sum(losses, Decimal(0)) if losses else None,
        expectancy=sum(nets, Decimal(0)) / len(nets) if nets else None,
        mean_profit=sum(wins, Decimal(0)) / len(wins) if wins else None,
        mean_loss=sum(losses, Decimal(0)) / len(losses) if losses else None,
        realized_rr=(
            (sum(wins, Decimal(0)) / len(wins)) / -(sum(losses, Decimal(0)) / len(losses))
            if wins and losses
            else None
        ),
        longest_winning_streak=longest_wins,
        longest_losing_streak=longest_losses,
        max_realized_drawdown=max((point.drawdown for point in curve), default=None),
        total_cost=sum((trade.total_cost_cash or Decimal(0) for trade in closed), Decimal(0))
        if closed
        else None,
        mean_mfe_ticks=sum((trade.mfe_ticks or Decimal(0) for trade in closed), Decimal(0))
        / len(closed)
        if closed
        else None,
        mean_mae_ticks=sum((trade.mae_ticks or Decimal(0) for trade in closed), Decimal(0))
        / len(closed)
        if closed
        else None,
        mean_holding_seconds=sum(holds, Decimal(0)) / len(holds) if holds else None,
        cost_components={
            name: sum((getattr(trade, field) or Decimal(0) for trade in closed), Decimal(0))
            if closed
            else None
            for name, field in (
                ("spread", "spread_cash"),
                ("commission", "commission_cash"),
                ("slippage", "slippage_cash"),
                ("swap_credit", "swap_cash_delta"),
            )
        },
        settled_periods=periods,
        unavailable={
            **({"trade_statistics": "NO_SETTLED_TRADES"} if not nets else {}),
            **({"profit_factor": "NO_NEGATIVE_SETTLED_TRADES"} if not losses else {}),
            **(
                {"realized_rr": "REQUIRES_WINNING_AND_LOSING_TRADES"}
                if not (wins and losses)
                else {}
            ),
        },
        balance=tuple(curve),
        trades=ledger,
    )


def execute_owner_study(strategy_id: UUID, params: OwnerStudy, seed: int) -> OwnerStudyReport:
    feed, decisions = _fixture(params, seed)
    scenario = Scenario(
        "base",
        Decimal(1),
        params.slippage_ticks,
        params.slippage_ticks,
        params.commission_per_lot_side,
        params.commission_per_lot_side,
        timedelta(),
    )
    replay = replay_owner_portfolios(
        feed,
        decisions,
        scenario=scenario,
        account=ResearchAccount(TICK_SIZE, Decimal(1), params.lots, params.capital, Decimal(20)),
        smoothing=params.smoothing,
        research_sizing=True,
    )
    return OwnerStudyReport(
        strategy_id=strategy_id,
        parameters=params,
        source_sha256=replay.source_sha256,
        portfolios=[
            summarize_portfolio(row.variant, row.ledger, params.capital)
            for row in replay.portfolios
        ],
        unavailable={
            "equity": "NO_MARK_TO_MARKET_SERIES",
            "sharpe": "NO_PERIODIC_EQUITY_SERIES",
            "sortino": "NO_PERIODIC_EQUITY_SERIES",
            "calmar": "NO_ANNUALIZED_EQUITY_SERIES",
            "verified_broker_costs": "SYNTHETIC_COST_SCENARIO",
        },
    )

"""Replay the three explicit owner research variants on one broker's evidence."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.strategy_core.backtest import (
    ReplayTrade,
    ResearchAccount,
    RolloverEvent,
    tick_backtest,
)
from packages.strategy_core.broker_comparison import Broker, Opportunity
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.owner_research_signals import ClosedCandle, closed_h4_atr_at
from packages.strategy_core.signals import Signal

type Variant = Literal["FIXED", "ATR_A", "ATR_B"]
VARIANTS: tuple[Variant, ...] = ("FIXED", "ATR_A", "ATR_B")


@dataclass(frozen=True)
class OwnerReplayFeed:
    """A distinct broker feed with H4 prices and executable quotes in ticks."""

    broker: Broker
    provenance: Literal["SYNTHETIC", "VERIFIED_REAL", "UNVERIFIED_DST"]
    source_sha256: str
    data_use_approved: bool
    costs_verified: bool
    h4: tuple[ClosedCandle, ...]
    quotes: tuple[ObservedQuote, ...]
    rollovers: tuple[RolloverEvent, ...]


@dataclass(frozen=True)
class PortfolioReplay:
    variant: Variant
    ledger: tuple[ReplayTrade, ...]
    opportunities: tuple[Opportunity, ...]
    busy: int


@dataclass(frozen=True)
class OwnerReplay:
    broker: Broker
    source_sha256: str
    provenance: Literal["SYNTHETIC", "VERIFIED_REAL"]
    portfolios: tuple[PortfolioReplay, ...]


def replay_owner_portfolios(
    feed: OwnerReplayFeed,
    signals: tuple[Signal, ...],
    *,
    scenario: Scenario,
    account: ResearchAccount,
    smoothing: Literal["sma_tr", "wilder"],
    observed_through: datetime | None = None,
    research_sizing: bool = False,
) -> OwnerReplay:
    if not feed.data_use_approved or feed.provenance == "UNVERIFIED_DST":
        raise ValueError("Feed is not admitted for comparative replay")
    if feed.provenance == "VERIFIED_REAL" and not feed.costs_verified:
        raise ValueError("Broker costs have not been verified")
    if len(feed.source_sha256) != 64 or any(
        c not in "0123456789abcdef" for c in feed.source_sha256
    ):
        raise ValueError("Replay feed requires a source SHA-256")
    if account.lots != Decimal("0.01") and not (research_sizing and feed.provenance == "SYNTHETIC"):
        raise ValueError("Owner replay requires a 0.01-lot portfolio")
    if account.venue is not None:
        venue_size = account.venue.volume(account.lots)
        if isinstance(venue_size, Decimal) and venue_size != account.lots:
            raise ValueError("Broker volume grid cannot represent the comparison lot")
    decisions = tuple(signal.available_at for signal in signals)
    observations = closed_h4_atr_at(feed.h4, decisions, smoothing=smoothing)
    atr_ticks = {
        signal.breakout_id: value
        for signal, value in zip(signals, observations, strict=True)
        if value is not None
    }
    results = tick_backtest(
        signals,
        feed.quotes,
        scenario=scenario,
        account=account,
        pip_size=Decimal("0.01"),
        entry_atr_ticks=atr_ticks,
        atr_reward_multiple=Decimal(2),
        rollovers=feed.rollovers,
        observed_through=observed_through,
        fixed_policy="OWNER_CANDIDATE",
    )
    signal_times = {signal.breakout_id: signal.available_at for signal in signals}
    portfolios: list[PortfolioReplay] = []
    for variant in VARIANTS:
        ledger = tuple(row for row in results if row.portfolio == variant)
        opportunities = tuple(
            Opportunity(
                row.breakout_id,
                signal_times[row.breakout_id],
                row.net_cash / row.initial_risk_cash
                if row.net_cash is not None and row.initial_risk_cash
                else None,
                row.initial_risk_cash,
                row.reason,
            )
            for row in ledger
        )
        portfolios.append(
            PortfolioReplay(
                variant, ledger, opportunities, sum(row.reason == "BUSY" for row in ledger)
            )
        )
    return OwnerReplay(feed.broker, feed.source_sha256, feed.provenance, tuple(portfolios))

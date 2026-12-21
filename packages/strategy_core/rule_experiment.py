"""Bounded next-observation replay. No production signals or market data."""

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field

from packages.strategy_core.backtest import ReplayTrade, ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.research_rules import ResearchRules, RuleTape, StrictModel, replay_rules
from packages.strategy_core.signals import Side, Signal


class RuleExperiment(StrictModel):
    tape: RuleTape
    side: Side
    slip_each: int = Field(strict=True, ge=0, le=500)
    fee_hundredths_each: int = Field(strict=True, ge=0, le=10000)
    max_deviation: int = Field(strict=True, ge=0, le=10000)
    reward_atr: int = Field(strict=True, ge=1, le=20)


class RuleReport(StrictModel):
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"
    strategy: UUID
    fingerprint: str
    trades: list[ReplayTrade]
    pending_entries: int
    awaiting_exit_quotes: int
    missing_rules: int


def run_experiment(key: UUID, rules: ResearchRules, body: RuleExperiment) -> RuleReport:
    steps = replay_rules(rules, body.tape).steps
    bars = body.tape.bars[: len(steps)]
    if (
        not bars
        or bars[0].provenance != "SYNTHETIC"
        or bars[0].available_at.date() != bars[-1].available_at.date()
    ):
        raise ValueError("Single-day synthetic tapes only")
    quotes: list[ObservedQuote] = []
    signals: list[Signal] = []
    atr: dict[str, Decimal] = {}
    exits = {}
    pending = waiting = 0
    active = ""
    for i, (bar, step) in enumerate(zip(bars, steps, strict=True)):
        stamp = bar.available_at
        bid, spread = bar.metrics.get("close_ticks"), bar.metrics.get("spread_ticks")
        if not bid or spread is None or (i and stamp <= bars[i - 1].available_at):
            raise ValueError("Strict availability, positive bid and observed spread required")
        quotes.append(ObservedQuote(stamp, bid, bid + spread))
        if step.event == "ENTER":
            width = bar.metrics.get("atr_ticks")
            if not width:
                raise ValueError("Missing signal ATR")
            if i == len(steps) - 1:
                pending += 1
                continue
            active = f"rule-{i + 1}"
            reference = Decimal(bid + spread if body.side == "LONG" else bid)
            signals.append(Signal(active, stamp, body.side, 1, "trend", reference, reference))
            atr[active] = Decimal(width)
        elif step.event == "EXIT":
            exits[active] = stamp
            waiting += int(i == len(steps) - 1)
    fee = Decimal(body.fee_hundredths_each) / 100
    # Positive delay disallows the same quote even on one-microsecond tapes.
    trades = tick_backtest(
        tuple(signals),
        tuple(quotes),
        scenario=Scenario(
            "base", Decimal(1), body.slip_each, body.slip_each, fee, fee, timedelta(microseconds=1)
        ),
        account=ResearchAccount(
            Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(body.max_deviation)
        ),
        pip_size=Decimal("0.01"),
        entry_atr_ticks=atr,
        atr_reward_multiple=Decimal(body.reward_atr),
        rollovers=(),
        rule_exits=exits,
    )
    scope = body.model_dump(mode="json")
    scope["tape"]["bars"] = scope["tape"]["bars"][: len(steps)]
    fingerprint = hashlib.sha256(
        json.dumps(
            ["rule-next-v1", str(key), rules.model_dump(mode="json"), scope], sort_keys=True
        ).encode()
    ).hexdigest()
    return RuleReport(
        strategy=key,
        fingerprint=fingerprint,
        trades=list(trades),
        pending_entries=pending,
        awaiting_exit_quotes=waiting,
        missing_rules=sum(row.event == "MISSING" for row in steps),
    )

"""Causal historical research, with execution gated by private M1 and Bid/Ask evidence."""

import hashlib
import json
from bisect import bisect_right
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from packages.data.timebase import EventTimes, utc
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.backtest import ResearchAccount, RolloverEvent, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Rollover, Scenario
from packages.strategy_core.owner_portfolios import VARIANTS
from packages.strategy_core.owner_research_signals import (
    ClosedCandle,
    ConfirmedLow,
    ObservedBreak,
    closed_h4_atr_at,
    fixed_counter_buy,
)
from packages.strategy_core.research_rules import ResearchRules, StrictModel, TickCount
from packages.strategy_core.signals import Signal
from services.api.history_replay import HistoricalStep, collect, price, trace
from services.api.owner_chart import PERIODS, Candle
from services.api.owner_study import OwnerStudy, PortfolioSummary, summarize_portfolio

MAX_WITNESS_BYTES = 4_000_000
TICK_FLAG_BID = 2
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
type CandidateStatus = Literal[
    "ELIGIBLE",
    "RULE_REJECTED",
    "RULE_INPUT_MISSING",
    "CONFIRMATION_REJECTED",
    "NO_EXECUTION_EVIDENCE",
]


class HistoricalStudy(OwnerStudy):
    end: date = Field(ge=date(2000, 1, 1), le=date(2090, 1, 1))
    run_count: int = Field(strict=True, ge=2, le=15)
    spread_basis: Literal["OBSERVED", "FIXED_SCENARIO"]
    entry_window_seconds: int = Field(strict=True, gt=0, le=3600)
    max_entry_ticks: int = Field(strict=True, ge=0, le=10000)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if not 0 <= (self.end - self.start).days < 366:
            raise ValueError("Choose an inclusive window of at most 366 dates")
        return self


class Candidate(StrictModel):
    identity: str
    label_s: int
    side: Literal["LONG", "SHORT"]
    close_ticks: int
    status: CandidateStatus


class ExecutionBar(StrictModel):
    opened_at: AwareDatetime
    open_ticks: TickCount
    high_ticks: TickCount
    low_ticks: TickCount
    close_ticks: TickCount

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if (
            not 0
            < self.low_ticks
            <= min(self.open_ticks, self.close_ticks)
            <= max(self.open_ticks, self.close_ticks)
            <= self.high_ticks
        ):
            raise ValueError("Invalid execution bar")
        return self

    @property
    def ohlc(self) -> tuple[int, int, int, int]:
        return self.open_ticks, self.high_ticks, self.low_ticks, self.close_ticks


class TickRow(StrictModel):
    at: AwareDatetime
    bid: TickCount
    ask: TickCount
    flags: int | None = Field(default=None, strict=True, ge=0, le=2**32 - 1)


class ExecutionMinute(ExecutionBar):
    tick_volume: int = Field(strict=True, gt=0, le=50_000)
    quote_rows: int | None = Field(default=None, strict=True, gt=0, le=50_000)


class CounterBuy(StrictModel):
    confirmation: AwareDatetime
    low_observed_at: AwareDatetime
    low_identified_at: AwareDatetime
    low_ticks: TickCount
    bos_ticks: TickCount


class RolloverRow(StrictModel):
    at: AwareDatetime
    long_rate: Decimal
    short_rate: Decimal
    multiplier: Literal[1, 3]


class ExecutionWitness(StrictModel):
    """Prepared independently from native records and mounted read-only by deployment."""

    schema_version: Literal[1, 2]
    source: Literal["XCHIEF_XAUUSD_P_REVIEWED"]
    covered_from: AwareDatetime
    covered_through: AwareDatetime
    utc_offset_minutes: int = Field(strict=True, ge=-840, le=840)
    evidence_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    native_h4_sha256: list[str] = Field(min_length=1, max_length=366)
    tick_value_per_lot: Decimal = Field(gt=0, le=100)
    minutes: list[ExecutionMinute] = Field(min_length=1, max_length=10_000)
    ticks: list[TickRow] = Field(min_length=1, max_length=50_000)
    h1: list[ExecutionBar] = Field(default_factory=list, max_length=200)
    approved_lows: list[CounterBuy] = Field(default_factory=list, max_length=200)
    rollovers: list[RolloverRow] = Field(max_length=32)

    @model_validator(mode="after")
    def native_volume_evidence(self) -> Self:
        if self.schema_version == 2 and (
            any(row.flags is None for row in self.ticks)
            or any(row.quote_rows is None for row in self.minutes)
        ):
            raise ValueError("Native volume requires tick flags and independent quote row counts")
        return self


class HistoricalReport(StrictModel):
    strategy_id: UUID
    parameters: HistoricalStudy
    rules: ResearchRules
    provenance: Literal["RESEARCH_UNVERIFIED"] = "RESEARCH_UNVERIFIED"
    clock: Literal["UNVERIFIED_DST", "REVIEWED_UTC"]
    costs: Literal["HYPOTHETICAL"] = "HYPOTHETICAL"
    execution: Literal["STRUCTURAL_ONLY", "M1_CHECKED_BID_ASK"]
    source_sha256: str
    snapshot_days: list[date]
    source_hashes: list[str]
    m1_chart_days: list[date]
    quality: list[str]
    h4_steps: int
    h1_bars: int
    m1_bars: int
    tick_count: int
    gap_resets: int
    candidates: list[Candidate]
    portfolios: list[PortfolioSummary]
    unavailable: dict[str, str]


def _witness(root: Path, params: HistoricalStudy) -> tuple[ExecutionWitness, str] | None:
    directory = root / "xchief-execution-reviewed" / f"{params.start}_{params.end}"
    if not directory.resolve().is_relative_to(root.resolve()) or directory.is_symlink():
        raise ValueError("Unexpected witness location")
    if not directory.exists():
        return None
    files = sorted(directory.glob("*.json"))
    if len(files) != 1 or files[0].is_symlink():
        raise ValueError("Expected exactly one immutable execution witness")
    with files[0].open("rb") as stream:
        raw = stream.read(MAX_WITNESS_BYTES + 1)
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > MAX_WITNESS_BYTES or digest != files[0].stem:
        raise ValueError("Invalid execution witness digest or size")
    return ExecutionWitness.model_validate_json(raw), digest


def _stamp(label: int, offset: int) -> datetime:
    return datetime.fromtimestamp(label, UTC) - timedelta(minutes=offset)


def _candle(
    at: datetime, row: tuple[int, int, int, int], frame: Literal["H1", "H4"]
) -> ClosedCandle:
    end = at + HOUR * (1 if frame == "H1" else 4)
    _, high, low, close = row
    return ClosedCandle(
        frame,
        at,
        EventTimes(end, end, end),
        ClosedRange(Decimal(high), Decimal(low), Decimal(close)),
    )


def _prices(row: Candle) -> tuple[int, int, int, int]:
    return price(row.open), price(row.high), price(row.low), price(row.close)


def _validated_quotes(
    witness: ExecutionWitness,
    h4: list[Candle],
    snapshots: list[str],
) -> tuple[ObservedQuote, ...]:
    start, end = utc(witness.covered_from), utc(witness.covered_through)
    if (
        witness.native_h4_sha256 != snapshots
        or start.second
        or start.microsecond
        or start >= end
        or not h4
        or start != _stamp(h4[0].time, witness.utc_offset_minutes)
        or end != _stamp(h4[-1].time + PERIODS["H4"], witness.utc_offset_minutes)
        or end != start + MINUTE * len(witness.minutes)
        or any(b.time - a.time != PERIODS["H4"] for a, b in zip(h4, h4[1:], strict=False))
    ):
        raise ValueError("Execution witness does not cover the native H4 window")
    quotes = tuple(ObservedQuote(item.at, item.bid, item.ask) for item in witness.ticks)
    if any(a.available_at > b.available_at for a, b in zip(quotes, quotes[1:], strict=False)):
        raise ValueError("Tick order must preserve equal-timestamp observations")
    groups = groupby(
        zip(quotes, witness.ticks, strict=True),
        key=lambda pair: pair[0].available_at.replace(second=0, microsecond=0),
    )
    for index, (minute, group) in enumerate(zip(witness.minutes, groups, strict=True)):
        stamp, ticks = group
        pairs = tuple(ticks)
        bids = [quote.bid_ticks for quote, _ in pairs]
        if witness.schema_version == 2:
            if minute.quote_rows != len(pairs):
                raise ValueError("Native M1 and independent quote counts differ")
            volume = sum(bool(row.flags and row.flags & TICK_FLAG_BID) for _, row in pairs)
        else:
            volume = len(pairs)
        if (
            utc(minute.opened_at) != start + index * MINUTE
            or stamp != utc(minute.opened_at)
            or minute.tick_volume != volume
            or minute.ohlc != (bids[0], max(bids), min(bids), bids[-1])
        ):
            raise ValueError("Native M1 and tick coverage differ")
    for index, bar in enumerate(h4):
        minutes = witness.minutes[index * 240 : (index + 1) * 240]
        if len(minutes) != 240 or _prices(bar) != (
            minutes[0].open_ticks,
            max(row.high_ticks for row in minutes),
            min(row.low_ticks for row in minutes),
            minutes[-1].close_ticks,
        ):
            raise ValueError("Native H4 and M1 coverage differ")
    h1 = [utc(bar.opened_at) for bar in witness.h1]
    if h1 != sorted(set(h1)) or any(
        not start <= stamp <= end - HOUR or (stamp - start) % HOUR for stamp in h1
    ):
        raise ValueError("H1 bars fall outside the alignment of the admitted window")
    for hour, stamp in zip(witness.h1, h1, strict=True):
        index = (stamp - start) // MINUTE
        minutes = witness.minutes[index : index + 60]
        if hour.ohlc != (
            minutes[0].open_ticks,
            max(row.high_ticks for row in minutes),
            min(row.low_ticks for row in minutes),
            minutes[-1].close_ticks,
        ):
            raise ValueError("Native H1 and M1 coverage differ")
    rollover_stamps = [utc(row.at) for row in witness.rollovers]
    if rollover_stamps != sorted(set(rollover_stamps)) or any(
        not start < stamp <= end for stamp in rollover_stamps
    ):
        raise ValueError("Invalid rollover calendar")
    return quotes


def _shorts(steps: list[HistoricalStep], executable: bool) -> list[Candidate]:
    candidates = []
    for row in steps:
        if row.short_bos_ticks is None:
            continue
        status: CandidateStatus
        if row.entry_check.outcome == "MISSING":
            status = "RULE_INPUT_MISSING"
        elif row.entry_check.outcome == "NO_MATCH":
            status = "RULE_REJECTED"
        else:
            status = "ELIGIBLE" if executable else "NO_EXECUTION_EVIDENCE"
        candidates.append(
            Candidate(
                identity=f"h4-short-{row.close_label_s}",
                label_s=row.close_label_s,
                side="SHORT",
                close_ticks=row.close_ticks,
                status=status,
            )
        )
    return candidates


def _signals(
    steps: list[HistoricalStep],
    bars: list[Candle],
    candidates: list[Candidate],
    witness: ExecutionWitness,
    raw_quotes: tuple[ObservedQuote, ...],
) -> list[Signal]:
    offset = witness.utc_offset_minutes
    by_label = {row.close_label_s: row for row in steps}
    signals = []
    for candidate in candidates:
        if candidate.status == "ELIGIBLE":
            row = by_label[candidate.label_s]
            if row.short_box is None or row.short_bos_ticks is None:
                raise ValueError("Incomplete short BOS lineage")
            signals.append(
                Signal(
                    candidate.identity,
                    _stamp(candidate.label_s, offset),
                    "SHORT",
                    row.short_box.version,
                    "trend",
                    Decimal(row.close_ticks),
                    row.short_box.midpoint,
                    bos_reference_ticks=Decimal(row.short_bos_ticks),
                )
            )
    label_times = [_stamp(row.close_label_s, offset) for row in steps]
    h1 = {
        utc(row.opened_at) + HOUR: _candle(utc(row.opened_at), row.ohlc, "H1") for row in witness.h1
    }
    quotes_by_time: dict[datetime, ObservedQuote] = {}
    for observed_quote in raw_quotes:
        quotes_by_time.setdefault(observed_quote.available_at, observed_quote)
    used = set()
    for item in witness.approved_lows:
        at = utc(item.confirmation)
        if at in used:
            raise ValueError("Duplicate H1 confirmation")
        used.add(at)
        candle, previous = h1.get(at), h1.get(at - HOUR)
        row_index = bisect_right(label_times, at) - 1
        confirmation_row = steps[row_index] if row_index >= 0 else None
        box = confirmation_row.active_box if confirmation_row else None
        signal = None
        label = int((at + timedelta(minutes=offset)).timestamp())
        identity = f"h1-long-{label}"
        quote = quotes_by_time.get(at)
        if (
            candle
            and previous
            and confirmation_row
            and box
            and quote
            and at < label_times[row_index] + 4 * HOUR
        ):
            index = int((box.created_at - datetime(2000, 1, 1, tzinfo=UTC)).total_seconds()) - 1
            if not 0 <= index < len(bars):
                raise ValueError("Invalid B box lineage")
            projected = replace(box, created_at=_stamp(bars[index].time + PERIODS["H4"], offset))
            if confirmation_row.entry_check.outcome == "MATCH":
                signal = fixed_counter_buy(
                    identity,
                    ConfirmedLow(
                        Decimal(item.low_ticks), item.low_observed_at, item.low_identified_at
                    ),
                    ObservedBreak(candle, Decimal(item.bos_ticks), previous),
                    projected,
                    confirmation_quote=quote,
                    as_of=at,
                )
        candidates.append(
            Candidate(
                identity=identity,
                label_s=label,
                side="LONG",
                close_ticks=int(candle.prices.close) if candle else 0,
                status="ELIGIBLE" if signal else "CONFIRMATION_REJECTED",
            )
        )
        if signal:
            signals.append(signal)
    return sorted(signals, key=lambda row: (row.available_at, row.breakout_id))


def _portfolios(
    params: HistoricalStudy,
    witness: ExecutionWitness,
    h4: list[Candle],
    steps: list[HistoricalStep],
    signals: list[Signal],
    quotes: tuple[ObservedQuote, ...],
) -> list[PortfolioSummary]:
    h4_candles = tuple(
        _candle(_stamp(row.time, witness.utc_offset_minutes), _prices(row), "H4") for row in h4
    )
    atr = closed_h4_atr_at(
        h4_candles, tuple(row.available_at for row in signals), smoothing=params.smoothing
    )
    if params.spread_basis == "FIXED_SCENARIO":
        quotes = tuple(
            ObservedQuote(row.available_at, row.bid_ticks, row.bid_ticks + params.spread_ticks)
            for row in quotes
        )
    exits = [
        _stamp(row.close_label_s, witness.utc_offset_minutes)
        for row in steps
        if row.exit_check.outcome == "MATCH"
    ]
    rules_exits = {
        row.breakout_id: exits[index]
        for row in signals
        if (index := bisect_right(exits, row.available_at)) < len(exits)
    }
    ledger = tick_backtest(
        tuple(signals),
        quotes,
        scenario=Scenario(
            "base",
            Decimal(1),
            params.slippage_ticks,
            params.slippage_ticks,
            params.commission_per_lot_side,
            params.commission_per_lot_side,
            timedelta(microseconds=1),
            timedelta(seconds=params.entry_window_seconds),
        ),
        account=ResearchAccount(
            Decimal("0.01"),
            witness.tick_value_per_lot,
            params.lots,
            params.capital,
            Decimal(params.max_entry_ticks),
        ),
        pip_size=Decimal("0.01"),
        entry_atr_ticks={
            row.breakout_id: value
            for row, value in zip(signals, atr, strict=True)
            if value is not None
        },
        atr_reward_multiple=Decimal(2),
        rollovers=tuple(
            RolloverEvent(
                row.at,
                Rollover(row.long_rate, row.multiplier),
                Rollover(row.short_rate, row.multiplier),
            )
            for row in witness.rollovers
        ),
        observed_through=witness.covered_through,
        rule_exits=rules_exits,
        fixed_policy="OWNER_CANDIDATE",
    )
    sides = {row.breakout_id: row.side for row in signals}
    return [
        summarize_portfolio(
            variant, tuple(row for row in ledger if row.portfolio == variant), params.capital, sides
        )
        for variant in VARIANTS
    ]


def historical_study(
    root: Path, key: UUID, rules: ResearchRules, params: HistoricalStudy
) -> HistoricalReport:
    days = (params.end - params.start).days + 1
    h4, snapshots, sources, quality, observed = collect(
        root, "xchief-h4-native", params.start, days
    )
    # Derived chart data is evidence of chart availability only, never executable quotes.
    m1_days: list[date] = []
    m1_quality: set[str] = set()
    for day in observed:
        _, m1_snapshots, m1_sources, issues, available = collect(root, "xchief-m1-derived", day, 1)
        m1_days.extend(available)
        m1_quality.update(issues)
        sources.extend(m1_snapshots)
        sources.extend(m1_sources)
    sources = sorted(set(sources))
    steps, gaps, _ = trace(h4, "H4", rules, params.run_count)
    admitted = _witness(root, params)
    candidates = _shorts(steps, admitted is not None)
    portfolios = []
    counts = (0, 0, 0)
    unavailable = {
        "broker_costs": "HYPOTHETICAL_EXECUTION_COSTS",
        "equity": "SETTLED_BALANCE_ONLY_NO_MARK_TO_MARKET",
        "long_discovery": "B_REQUIRES_INDEPENDENTLY_APPROVED_ANNOTATION",
    }
    if admitted:
        witness, digest = admitted
        quotes = _validated_quotes(witness, h4, snapshots)
        signals = _signals(steps, h4, candidates, witness, quotes)
        portfolios = _portfolios(params, witness, h4, steps, signals, quotes)
        sources = sorted({*sources, digest, witness.evidence_sha256})
        counts = len(witness.h1), len(witness.minutes), len(quotes)
    else:
        unavailable["execution"] = "NO_REVIEWED_UTC_AND_COMPLETE_M1_BID_ASK"
    identity = hashlib.sha256(
        json.dumps(
            {
                "strategy": str(key),
                "rules": rules.model_dump(),
                "parameters": params.model_dump_json(),
                "snapshots": snapshots,
                "inputs": sources,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return HistoricalReport(
        strategy_id=key,
        parameters=params,
        rules=rules,
        clock="REVIEWED_UTC" if admitted else "UNVERIFIED_DST",
        execution="M1_CHECKED_BID_ASK" if admitted else "STRUCTURAL_ONLY",
        source_sha256=identity,
        snapshot_days=observed,
        source_hashes=sources,
        quality=sorted({*quality, *m1_quality}),
        m1_chart_days=m1_days,
        h4_steps=len(steps),
        h1_bars=counts[0],
        m1_bars=counts[1],
        tick_count=counts[2],
        gap_resets=gaps,
        candidates=sorted(candidates, key=lambda row: (row.label_s, row.side)),
        portfolios=portfolios,
        unavailable=unavailable,
    )

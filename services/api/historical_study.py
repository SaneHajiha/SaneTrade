"""Causal historical research, with execution gated by private M1 and Bid/Ask evidence."""

import hashlib
import json
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from typing import Annotated, Final, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, TypeAdapter, model_validator

from packages.data.timebase import EventTimes, utc
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.backtest import (
    ResearchAccount,
    RolloverEvent,
    StudyLimits,
    tick_backtest,
)
from packages.strategy_core.costs import ObservedQuote, Rollover, Scenario
from packages.strategy_core.geometry import Geometry
from packages.strategy_core.owner_portfolios import VARIANTS
from packages.strategy_core.owner_research_signals import (
    ClosedCandle,
    ConfirmedLow,
    ObservedBreak,
    closed_h4_atr_at,
    fixed_counter_buy,
)
from packages.strategy_core.research_rules import ResearchRules, StrictModel, TickCount
from packages.strategy_core.signals import FIXED_STOP_PRICE_V1, FIXED_TARGET_PRICE_V1, Signal
from packages.strategy_core.structure import GapPolicy, StructureState
from services.api.data_center import research_range
from services.api.history_replay import HistoricalStep, collect, price, trace
from services.api.owner_chart import PERIODS, Candle
from services.api.owner_study import OwnerStudy, PortfolioSummary, summarize_portfolio
from services.api.quote_chunks import Chunk, QuoteChunks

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


class ResearchControls(StrictModel):
    version: Literal["STUDIO_1"] = "STUDIO_1"
    mitigation: Literal["wick", "touch", "close"] = "wick"
    box_age: int | None = Field(default=None, ge=1, le=500, strict=True)
    min_height: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)
    max_height: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)
    atr_period: int = Field(default=14, strict=True, ge=2, le=100)
    stop_atr: Decimal = Field(default=Decimal(1), ge=0.1, le=20, decimal_places=2)
    target_atr: Decimal = Field(default=Decimal(2), ge=0.1, le=50, decimal_places=2)
    side: Literal["LONG", "SHORT", "BOTH"] = "BOTH"
    spread_limit: int | None = Field(default=None, strict=True, ge=0, le=10000)
    start_hour: int = Field(default=0, strict=True, ge=0, le=23)
    end_hour: int = Field(default=24, strict=True, ge=1, le=24)
    daily_count: int | None = Field(default=None, strict=True, ge=1, le=100)
    cooldown: int = Field(default=0, strict=True, ge=0, le=10080)
    initial_risk_cap: Decimal | None = Field(default=None, ge=0.01, le=100, decimal_places=2)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if (
            self.min_height is not None
            and self.max_height is not None
            and self.min_height > self.max_height
        ):
            raise ValueError("Inverted box height filters")
        if self.start_hour >= self.end_hour:
            raise ValueError("Invalid UTC range")
        return self

    def limits(self) -> StudyLimits:
        return StudyLimits(
            side=self.side,
            max_spread=self.spread_limit,
            start_utc=self.start_hour,
            end_utc=self.end_hour,
            max_initial_risk_pct=self.initial_risk_cap,
            after_stop_minutes=self.cooldown,
            daily_trades=self.daily_count,
            atr_factors=(self.stop_atr, self.target_atr),
        )


class HistoricalStudy(OwnerStudy):
    controls: ResearchControls | None = None
    end: date = Field(ge=date(2000, 1, 1), le=date(2090, 1, 1))
    run_count: int = Field(strict=True, ge=2, le=15)
    fixed_semantics: Literal["LEGACY_PIP_V1", "ABSOLUTE_PRICE_V1"] = "LEGACY_PIP_V1"
    fixed_stop_price: Decimal = Field(default=FIXED_STOP_PRICE_V1, gt=0, le=10000, multiple_of=0.01)
    fixed_target_price: Decimal = Field(
        default=FIXED_TARGET_PRICE_V1, gt=0, le=10000, multiple_of=0.01
    )
    run_variant: Literal["A", "B"] = "A"
    geometry: Geometry = "G1"
    run_max_span: int | None = Field(default=None, strict=True, ge=2, le=128)
    inside_ref: Literal["immediate_prev", "last_counted"] = "immediate_prev"
    inside_strict: bool = True
    doji_body_ratio: Decimal = Field(default=Decimal("0.1"), ge=0, le=1)
    normalize_levels: bool = False
    min_reward_risk: Literal["1.0", "1.25", "1.5", "2.0"] | None = None
    spread_basis: Literal["OBSERVED", "FIXED_SCENARIO"]
    commission_basis: Literal["SCENARIO", "DATED_XCHIEF"] = "SCENARIO"
    entry_window_seconds: int = Field(strict=True, gt=0, le=3600)
    confirmation_delay_seconds: int = Field(default=0, strict=True, ge=0, le=3600)
    max_entry_ticks: int = Field(strict=True, ge=0, le=10000)
    max_bos_ticks: int | None = Field(default=None, strict=True, ge=0, le=1000000)
    gap_policy: GapPolicy = "ignore"

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.controls and self.fixed_semantics != "ABSOLUTE_PRICE_V1":
            raise ValueError("New research rules require absolute prices")
        if self.fixed_semantics == "LEGACY_PIP_V1" and (
            self.fixed_stop_price != 20 or self.fixed_target_price != 40
        ):
            raise ValueError("Price distances require ABSOLUTE_PRICE_V1")
        if self.run_max_span is not None and self.run_max_span < self.run_count:
            raise ValueError("Run span must accommodate the configured count")
        if not 0 <= (self.end - self.start).days < 366:
            raise ValueError("Choose an inclusive window of at most 366 dates")
        if self.commission_basis == "DATED_XCHIEF" and (
            self.spread_basis != "OBSERVED"
            or self.spread_ticks != 0
            or self.commission_per_lot_side != 0
        ):
            raise ValueError("Dated commission needs observed spread and no scenario commission")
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


class ReviewedCommission(StrictModel):
    source: Literal["XCHIEF_ACCOUNT_TERMS_REVIEWED"]
    effective_from: AwareDatetime
    effective_through: AwareDatetime
    document_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    entry_usd_per_lot: Decimal = Field(ge=0, le=100)
    exit_usd_per_lot: Decimal = Field(ge=0, le=100)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if utc(self.effective_from) >= utc(self.effective_through):
            raise ValueError("Commission effective bounds must be increasing")
        return self


class WitnessHeader(StrictModel):
    """Prepared independently from native records and mounted read-only by deployment."""

    source: Literal["XCHIEF_XAUUSD_P_REVIEWED"]
    covered_from: AwareDatetime
    covered_through: AwareDatetime
    utc_offset_minutes: int = Field(strict=True, ge=-840, le=840)
    evidence_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    native_h4_sha256: list[str] = Field(min_length=1, max_length=366)
    tick_value_per_lot: Decimal = Field(gt=0, le=100)
    minutes: list[ExecutionMinute] = Field(min_length=1, max_length=10_000)
    h1: list[ExecutionBar] = Field(default_factory=list, max_length=200)
    approved_lows: list[CounterBuy] = Field(default_factory=list, max_length=200)
    rollovers: list[RolloverRow] = Field(max_length=32)
    commission_terms: ReviewedCommission | None = None


class ExecutionWitness(WitnessHeader):
    schema_version: Literal[1, 2]
    ticks: list[TickRow] = Field(min_length=1, max_length=50_000)

    @model_validator(mode="after")
    def native_volume_evidence(self) -> Self:
        if self.schema_version == 2 and (
            any(row.flags is None for row in self.ticks)
            or any(row.quote_rows is None for row in self.minutes)
        ):
            raise ValueError("Native volume requires tick flags and independent quote row counts")
        return self


class HistoricalWarmupWitness(StrictModel):
    source: Literal["XCHIEF_NATIVE_H4_POINT_IN_TIME_REVIEWED"]
    snapshot_sha256: list[Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]] = Field(
        min_length=1, max_length=24
    )
    bars: list[ExecutionBar] = Field(min_length=1, max_length=128)


class ChunkedExecutionWitness(WitnessHeader):
    schema_version: Literal[3]
    selection: Literal["FULL_DATES", "REVIEWED_SUBWINDOW"] = "FULL_DATES"
    chunks: list[Chunk] = Field(min_length=1, max_length=8192)
    warmup: HistoricalWarmupWitness | None = None

    @model_validator(mode="after")
    def match_declared_counts(self) -> Self:
        counts = [minute.quote_rows for minute in self.minutes]
        if any(count is None for count in counts) or sum(
            count for count in counts if count is not None
        ) != sum(chunk.rows for chunk in self.chunks):
            raise ValueError("Chunk rows must match independent minute quote counts")
        return self


type Witness = Annotated[
    ExecutionWitness | ChunkedExecutionWitness, Field(discriminator="schema_version")
]
WITNESS = TypeAdapter(Witness)


class HistoricalExecutionWindow(StrictModel):
    covered_from: AwareDatetime
    covered_through: AwareDatetime
    selection: Literal["FULL_DATES", "REVIEWED_SUBWINDOW"]
    h4_bars: int
    excluded_h4_bars: int


type HistoricalOutcome = Literal[
    "STRUCTURAL_ONLY",
    "INSUFFICIENT_WARMUP",
    "NO_SETUP",
    "NO_ELIGIBLE_SIGNAL",
    "NO_SETTLED_TRADE",
    "SETTLED",
]


class HistoricalDiagnostics(StrictModel):
    warmup_h4: int
    minimum_warmup_h4: int
    entry_signals: int
    candidate_statuses: dict[str, int]
    portfolio_outcomes: dict[str, dict[str, int]]
    result: HistoricalOutcome


class HistoricalChartBar(StrictModel):
    time: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    box_lower_ticks: int | None = None
    box_upper_ticks: int | None = None
    events: list[str] = Field(default_factory=list)


HISTORICAL_METRICS_VERSION: Final = "INITIAL_STOP_R_DECIMAL_ATR_V2"


class HistoricalReport(StrictModel):
    # None identifies unversioned reports produced by earlier workers.
    metrics_version: Literal["INITIAL_STOP_R_DECIMAL_ATR_V2"] | None = None
    strategy_id: UUID
    parameters: HistoricalStudy
    rules: ResearchRules
    provenance: Literal["RESEARCH_UNVERIFIED"] = "RESEARCH_UNVERIFIED"
    clock: Literal["UNVERIFIED_DST", "REVIEWED_UTC"]
    costs: Literal["HYPOTHETICAL", "DATED_XCHIEF_COMMISSION"] = "HYPOTHETICAL"
    commission_terms: ReviewedCommission | None = None
    execution: Literal["STRUCTURAL_ONLY", "M1_CHECKED_BID_ASK"]
    execution_window: HistoricalExecutionWindow | None = None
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
    diagnostics: HistoricalDiagnostics | None = None
    chart_bars: list[HistoricalChartBar] = Field(default_factory=list)


def _witness(root: Path, start: date, end: date) -> tuple[Witness, str, Path] | None:
    directory = root / "xchief-execution-reviewed" / f"{start}_{end}"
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
    return WITNESS.validate_json(raw), digest, directory


class HistoricalCoverage(StrictModel):
    start: date
    end: date
    calendar_days: int
    h4_days: int
    h4_candles: int
    h4_rejected: int
    m1_chart_days: int
    m1_chart_candles: int
    m1_chart_rejected: int
    execution_witness: Literal["MISSING", "REJECTED", "MANIFEST_CHECKED"]
    dated_commission_available: bool = False


def historical_coverage(root: Path, start: date, end: date) -> HistoricalCoverage:
    h4, m1 = research_range(root, start, end)
    state: Literal["MISSING", "REJECTED", "MANIFEST_CHECKED"]
    terms = None
    try:
        witness = _witness(root, start, end)
        state = "MANIFEST_CHECKED" if witness is not None else "MISSING"
        if witness is not None:
            terms = _applicable_commission(witness[0])
    except (OSError, ValueError):
        state = "REJECTED"
    return HistoricalCoverage(
        start=start,
        end=end,
        calendar_days=(end - start).days + 1,
        h4_days=h4.valid_snapshots,
        h4_candles=h4.candles,
        h4_rejected=h4.rejected_snapshots,
        m1_chart_days=m1.valid_snapshots,
        m1_chart_candles=m1.candles,
        m1_chart_rejected=m1.rejected_snapshots,
        execution_witness=state,
        dated_commission_available=terms is not None,
    )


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


def _execution_bars(witness: Witness, bars: list[Candle]) -> list[Candle]:
    """Only an explicitly reviewed chunked witness can narrow the execution scope."""
    if not isinstance(witness, ChunkedExecutionWitness) or witness.selection == "FULL_DATES":
        return bars
    start, end = utc(witness.covered_from), utc(witness.covered_through)
    inside = [bar for bar in bars if start <= _stamp(bar.time, witness.utc_offset_minutes) < end]
    if not inside or len(inside) == len(bars):
        raise ValueError("Reviewed subwindow must be a strict subset of the native H4 selection")
    return inside


def _warmup_bars(root: Path, witness: Witness) -> tuple[list[Candle], list[str]]:
    if not isinstance(witness, ChunkedExecutionWitness) or witness.warmup is None:
        return [], []
    warmup = witness.warmup
    end = utc(witness.covered_from)
    period = timedelta(seconds=PERIODS["H4"])
    expected_start = end - len(warmup.bars) * period
    if any(
        utc(bar.opened_at) != expected_start + index * period
        for index, bar in enumerate(warmup.bars)
    ):
        raise ValueError("Warm-up must be contiguous and end before the first evaluation bar")
    offset = timedelta(minutes=witness.utc_offset_minutes)
    start_day, last_day = (expected_start + offset).date(), (end - period + offset).date()
    native, snapshots, sources, _, _ = collect(
        root, "xchief-h4-native", start_day, (last_day - start_day).days + 1
    )
    selected = [
        bar
        for bar in native
        if expected_start <= _stamp(bar.time, witness.utc_offset_minutes) < end
    ]
    if (
        snapshots != warmup.snapshot_sha256
        or len(selected) != len(warmup.bars)
        or any(
            _stamp(bar.time, witness.utc_offset_minutes) != utc(reference.opened_at)
            or _prices(bar) != reference.ohlc
            for bar, reference in zip(selected, warmup.bars, strict=True)
        )
    ):
        raise ValueError("Warm-up does not match the reviewed native H4 archive")
    return selected, [*snapshots, *sources]


def _validated_quotes(
    witness: Witness,
    h4: list[Candle],
    snapshots: list[str],
    directory: Path | None = None,
    heartbeat: Callable[[], None] | None = None,
) -> Sequence[ObservedQuote]:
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
    quotes: Sequence[ObservedQuote]
    pairs: Iterator[tuple[ObservedQuote, int | None]]
    if isinstance(witness, ChunkedExecutionWitness):
        if directory is None:
            raise ValueError("Chunked witness directory is missing")
        chunked = QuoteChunks(directory / "chunks", witness.chunks, heartbeat=heartbeat)
        quotes = chunked
        pairs = ((ObservedQuote(row.at, row.bid, row.ask), row.flags) for row in chunked.records())
    else:
        inline = tuple(ObservedQuote(row.at, row.bid, row.ask) for row in witness.ticks)
        quotes = inline
        pairs = ((quote, row.flags) for quote, row in zip(inline, witness.ticks, strict=True))
    groups = groupby(pairs, key=lambda pair: pair[0].available_at.replace(second=0, microsecond=0))
    previous = start
    for index, (minute, group) in enumerate(zip(witness.minutes, groups, strict=True)):
        stamp, ticks = group
        first = high = low = last = count = volume = 0
        for quote, flags in ticks:
            if quote.available_at < previous or quote.ask_ticks > 10**12:
                raise ValueError("Tick order or price violates witness contract")
            previous = quote.available_at
            last = quote.bid_ticks
            if not count:
                first = low = high = last
            low, high = min(low, last), max(high, last)
            count += 1
            volume += witness.schema_version == 1 or bool(flags and flags & TICK_FLAG_BID)
        if witness.schema_version != 1 and minute.quote_rows != count:
            raise ValueError("Native M1 and independent quote counts differ")
        if (
            utc(minute.opened_at) != start + index * MINUTE
            or stamp != utc(minute.opened_at)
            or minute.tick_volume != volume
            or minute.ohlc != (first, high, low, last)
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
    witness: WitnessHeader,
    raw_quotes: Sequence[ObservedQuote],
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
    used = set()
    for item in witness.approved_lows:
        at = utc(item.confirmation)
        if not utc(witness.covered_from) <= at < utc(witness.covered_through):
            raise ValueError("Approved confirmation is outside the evaluation window")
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
        quote_index = bisect_left(raw_quotes, at, key=lambda quote: quote.available_at)
        quote = raw_quotes[quote_index] if quote_index < len(raw_quotes) else None
        if (
            candle
            and previous
            and confirmation_row
            and box
            and quote
            and quote.available_at == at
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


def _applicable_commission(witness: WitnessHeader) -> ReviewedCommission | None:
    terms = witness.commission_terms
    if terms is None:
        return None
    if not (
        utc(terms.effective_from)
        <= utc(witness.covered_from)
        < utc(witness.covered_through)
        <= utc(terms.effective_through)
    ):
        return None
    return terms


def _portfolios(
    params: HistoricalStudy,
    witness: WitnessHeader,
    h4: list[Candle],
    steps: list[HistoricalStep],
    signals: list[Signal],
    quotes: Sequence[ObservedQuote],
    reviewed_commission: ReviewedCommission | None = None,
) -> list[PortfolioSummary]:
    h4_candles = tuple(
        _candle(_stamp(row.time, witness.utc_offset_minutes), _prices(row), "H4") for row in h4
    )
    atr = closed_h4_atr_at(
        h4_candles,
        tuple(row.available_at for row in signals),
        smoothing=params.smoothing,
        period=params.controls.atr_period if params.controls else 14,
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
            reviewed_commission.entry_usd_per_lot
            if reviewed_commission
            else params.commission_per_lot_side,
            reviewed_commission.exit_usd_per_lot
            if reviewed_commission
            else params.commission_per_lot_side,
            timedelta(
                seconds=params.confirmation_delay_seconds,
                microseconds=0 if params.confirmation_delay_seconds else 1,
            ),
            timedelta(seconds=params.entry_window_seconds),
        ),
        account=ResearchAccount(
            Decimal("0.01"),
            witness.tick_value_per_lot,
            params.lots,
            params.capital,
            Decimal(params.max_entry_ticks),
            r_basis="INITIAL_STOP",
            max_bos_ticks=params.max_bos_ticks,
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
        fixed_policy=(
            "OWNER_ABSOLUTE_V1"
            if params.fixed_semantics == "ABSOLUTE_PRICE_V1"
            else "OWNER_CANDIDATE"
        ),
        limits=params.controls.limits() if params.controls else StudyLimits(),
        fixed_distances=(params.fixed_stop_price, params.fixed_target_price),
        normalize_levels=params.normalize_levels,
        min_reward_risk=Decimal(params.min_reward_risk) if params.min_reward_risk else None,
        audit_geometry=True,
        cancel_pending_on_rule_exit=params.confirmation_delay_seconds > 0,
        fixed_spread_ticks=params.spread_ticks if params.spread_basis == "FIXED_SCENARIO" else None,
    )
    sides = {row.breakout_id: row.side for row in signals}
    return [
        summarize_portfolio(
            variant, tuple(row for row in ledger if row.portfolio == variant), params.capital, sides
        )
        for variant in VARIANTS
    ]


def _decision_spreads(
    bars: list[Candle], quotes: Sequence[ObservedQuote], offset: int
) -> dict[int, int]:
    """Last observed bid/ask in the closing minute, never a post-close fill or scenario."""
    result = {}
    for bar in bars:
        label = bar.time + PERIODS["H4"]
        close = _stamp(label, offset)
        index = bisect_left(quotes, close, key=lambda q: q.available_at) - 1
        if index >= 0:
            quote = quotes[index]
            if close - MINUTE <= quote.available_at < close:
                result[label] = quote.ask_ticks - quote.bid_ticks
    return result


def structure_trace(
    replay_h4: list[Candle],
    rules: ResearchRules,
    params: HistoricalStudy,
    boundary: int | None,
    spreads: dict[int, int],
    observe: Callable[[StructureState, Decimal | None], None] | None = None,
) -> tuple[list[HistoricalStep], int, int]:
    """The preview and execution worker use the same causal structure and rule settings."""
    return trace(
        replay_h4,
        "H4",
        rules,
        params.run_count,
        evaluation_from_label=boundary,
        gap_policy=params.gap_policy,
        decision_spreads=spreads,
        smoothing=params.smoothing,
        atr_period=params.controls.atr_period if params.controls else 14,
        mitigation=params.controls.mitigation if params.controls else "wick",
        box_age=params.controls.box_age if params.controls else None,
        min_height=params.controls.min_height if params.controls else None,
        max_height=params.controls.max_height if params.controls else None,
        observe=observe,
        run_variant=params.run_variant,
        geometry=params.geometry,
        trace_box_wait=True,
        run_max_span=params.run_max_span,
        inside_ref=params.inside_ref,
        inside_strict=params.inside_strict,
        doji_body_ratio=params.doji_body_ratio,
    )


def historical_study(
    root: Path,
    key: UUID,
    rules: ResearchRules,
    params: HistoricalStudy,
    *,
    heartbeat: Callable[[], None] | None = None,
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
    admitted = _witness(root, params.start, params.end)
    execution_h4 = _execution_bars(admitted[0], h4) if admitted else h4
    warmup, warmup_sources = _warmup_bars(root, admitted[0]) if admitted else ([], [])
    replay_h4 = [*warmup, *execution_h4]
    boundary = execution_h4[0].time if warmup and execution_h4 else None
    quotes: Sequence[ObservedQuote] = ()
    spreads = {}
    if admitted:
        witness, digest, directory = admitted
        quotes = _validated_quotes(witness, execution_h4, snapshots, directory, heartbeat)
        spreads = _decision_spreads(execution_h4, quotes, witness.utc_offset_minutes)
    steps, gaps, _ = structure_trace(replay_h4, rules, params, boundary, spreads)
    evaluation_steps = [row for row in steps if boundary is None or row.close_label_s > boundary]
    execution_window = None
    commission = None
    candidates = _shorts(evaluation_steps, admitted is not None)
    portfolios = []
    signals: list[Signal] = []
    counts = (0, 0, 0)
    unavailable = {
        "broker_costs": "HYPOTHETICAL_EXECUTION_COSTS",
        "long_discovery": "B_REQUIRES_INDEPENDENTLY_APPROVED_ANNOTATION",
    }
    minimum_warmup = max(
        params.controls.atr_period + 1 if params.controls else 15,
        params.run_count + 1,
        *(
            condition.lag + 1
            for group in (rules.entry, rules.exit)
            for condition in group.conditions
        ),
    )
    insufficient_warmup = admitted is not None and len(warmup) < minimum_warmup
    if insufficient_warmup:
        unavailable["warmup"] = "INSUFFICIENT_REVIEWED_PRE_WINDOW_H4"
    if params.commission_basis == "DATED_XCHIEF":
        commission = _applicable_commission(admitted[0]) if admitted else None
        if commission is None:
            raise ValueError("Dated account commission evidence is missing or out of range")
        unavailable["broker_costs"] = "SLIPPAGE_REMAINS_HYPOTHETICAL"
    if admitted:
        witness, digest, directory = admitted
        if (
            isinstance(witness, ChunkedExecutionWitness)
            and witness.selection == "REVIEWED_SUBWINDOW"
        ):
            # The right endpoint is exclusive. A signal there has no executable quote.
            stop = utc(witness.covered_through)
            candidates = [
                candidate.model_copy(update={"status": "NO_EXECUTION_EVIDENCE"})
                if candidate.status == "ELIGIBLE"
                and _stamp(candidate.label_s, witness.utc_offset_minutes) >= stop
                else candidate
                for candidate in candidates
            ]
        excluded_bars = len(h4) - len(execution_h4)
        execution_window = HistoricalExecutionWindow(
            covered_from=witness.covered_from,
            covered_through=witness.covered_through,
            selection="REVIEWED_SUBWINDOW" if excluded_bars else "FULL_DATES",
            h4_bars=len(execution_h4),
            excluded_h4_bars=excluded_bars,
        )
        signals = _signals(steps, replay_h4, candidates, witness, quotes)
        portfolios = _portfolios(
            params, witness, replay_h4, evaluation_steps, signals, quotes, commission
        )
        sources = sorted({*sources, digest, witness.evidence_sha256, *warmup_sources})
        counts = len(witness.h1), len(witness.minutes), len(quotes)
    if not any(p.max_liquidation_drawdown is not None for p in portfolios):
        unavailable["equity"] = "NO_MARKED_POSITION"
    if not admitted:
        unavailable["execution"] = "NO_REVIEWED_UTC_AND_COMPLETE_M1_BID_ASK"
    defaults = {
        name
        for name, value in (
            ("controls", None),
            ("commission_basis", "SCENARIO"),
            ("normalize_levels", False),
            ("min_reward_risk", None),
            ("fixed_semantics", "LEGACY_PIP_V1"),
            ("fixed_stop_price", Decimal(20)),
            ("fixed_target_price", Decimal(40)),
            ("run_variant", "A"),
            ("geometry", "G1"),
            ("run_max_span", None),
            ("inside_ref", "immediate_prev"),
            ("inside_strict", True),
            ("doji_body_ratio", Decimal("0.1")),
        )
        if getattr(params, name) == value
    }
    fingerprint_params = params.model_dump_json(exclude=defaults)
    identity = hashlib.sha256(
        json.dumps(
            {
                "strategy": str(key),
                "rules": rules.model_dump(),
                "parameters": fingerprint_params,
                "metrics_version": HISTORICAL_METRICS_VERSION,
                "snapshots": snapshots,
                "inputs": sources,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    result: HistoricalOutcome
    if admitted is None:
        result = "STRUCTURAL_ONLY"
    elif insufficient_warmup:
        result = "INSUFFICIENT_WARMUP"
    elif not candidates:
        result = "NO_SETUP"
    elif not signals:
        result = "NO_ELIGIBLE_SIGNAL"
    else:
        result = "SETTLED" if any(book.settled for book in portfolios) else "NO_SETTLED_TRADE"
    by_close = {row.close_label_s: row for row in evaluation_steps}
    offset_seconds = admitted[0].utc_offset_minutes * 60 if admitted else 0
    chart_bars = []
    for bar in execution_h4:
        step = by_close.get(bar.time + PERIODS["H4"])
        opened, high, low, closed = _prices(bar)
        chart_bars.append(
            HistoricalChartBar(
                time=bar.time - offset_seconds,
                open_ticks=opened,
                high_ticks=high,
                low_ticks=low,
                close_ticks=closed,
                box_lower_ticks=step.lower_ticks if step else None,
                box_upper_ticks=step.upper_ticks if step else None,
                events=step.events if step else [],
            )
        )
    return HistoricalReport(
        metrics_version=HISTORICAL_METRICS_VERSION,
        strategy_id=key,
        parameters=params,
        rules=rules,
        clock="REVIEWED_UTC" if admitted else "UNVERIFIED_DST",
        costs="DATED_XCHIEF_COMMISSION" if commission else "HYPOTHETICAL",
        commission_terms=commission,
        execution="M1_CHECKED_BID_ASK" if admitted else "STRUCTURAL_ONLY",
        execution_window=execution_window,
        source_sha256=identity,
        snapshot_days=observed,
        source_hashes=sources,
        quality=sorted({*quality, *m1_quality}),
        m1_chart_days=m1_days,
        h4_steps=len(evaluation_steps),
        h1_bars=counts[0],
        m1_bars=counts[1],
        tick_count=counts[2],
        gap_resets=gaps,
        candidates=sorted(candidates, key=lambda row: (row.label_s, row.side)),
        portfolios=portfolios,
        unavailable=unavailable,
        diagnostics=HistoricalDiagnostics(
            warmup_h4=len(warmup),
            minimum_warmup_h4=minimum_warmup,
            entry_signals=len(signals),
            candidate_statuses=dict(Counter(row.status for row in candidates)),
            portfolio_outcomes={
                book.variant: dict(Counter(row.rejection or row.reason for row in book.trades))
                for book in portfolios
            },
            result=result,
        ),
        chart_bars=chart_bars,
    )

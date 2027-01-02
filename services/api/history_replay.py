"""Owner-only, ordinal replay of private xChief charts. No UTC or fill inference."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field

from packages.data.timebase import EventTimes
from packages.strategy_core.atr import ClosedRange, atr_series
from packages.strategy_core.events import BarClosed
from packages.strategy_core.geometry import Geometry, PriorRange
from packages.strategy_core.research_rules import (
    ClosedObservation,
    Metric,
    ResearchRules,
    RuleCheck,
    StrictModel,
    evaluate_group,
)
from packages.strategy_core.runs import RunConfirmed, RunPolicy
from packages.strategy_core.structure import (
    BoxVersion,
    GapPolicy,
    MitigationMode,
    StructurePolicy,
    StructureState,
    step_structure,
)
from services.api.owner_chart import PERIODS, Candle, Frame, chart

# Observed xChief XAUUSD.p tick increment in the sanitized S1 snapshot.
INCREMENT = Decimal("0.01")


class HistoryRequest(StrictModel):
    dataset: Literal["xchief-h4-native", "xchief-m1-derived"]
    start: date
    days: int = Field(strict=True, ge=1, le=32)
    through_label: int | None = Field(default=None, strict=True, ge=1)
    preset: Literal["A_G1_RESEARCH"]
    run_count: int = Field(strict=True, ge=2, le=15)


class HistoricalStep(StrictModel):
    close_label_s: int
    next_observed_label_s: int
    open_ticks: int
    high_ticks: int
    low_ticks: int
    close_ticks: int
    lower_ticks: int | None
    upper_ticks: int | None
    events: list[str]
    action: Literal["ENTER", "EXIT", "HOLD", "WAIT", "MISSING"]
    missing: list[str]
    entry_check: RuleCheck
    exit_check: RuleCheck
    short_bos_ticks: int | None
    short_box: BoxVersion | None
    active_box: BoxVersion | None


class HistoryReport(StrictModel):
    strategy: UUID
    request: HistoryRequest
    rules: ResearchRules
    timeframe: Frame
    data_status: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    clock: Literal["SERVER_LABEL_ONLY"] = "SERVER_LABEL_ONLY"
    quality: list[str]
    snapshots: list[str]
    source_hashes: list[str]
    trace_sha256: str
    steps: list[HistoricalStep]
    gap_reset_count: int
    interrupted_positions: int
    research_only: Literal[True] = True


def price(value: float) -> int:
    ticks = Decimal(str(value)) / INCREMENT
    if not ticks.is_finite() or ticks != ticks.to_integral_value() or not 0 < ticks <= 10**12:
        raise ValueError("Off-grid price")
    return int(ticks)


def collect(
    root: Path,
    dataset: Literal["xchief-h4-native", "xchief-m1-derived"],
    start: date,
    days: int,
    through_label: int | None = None,
) -> tuple[list[Candle], list[str], list[str], list[str], list[date]]:
    period: Frame = "H4" if dataset == "xchief-h4-native" else "M1"
    folder = root / dataset
    if folder.is_symlink() or not folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("Unexpected chart root")
    series: list[Candle] = []
    snapshots = []
    sources = set()
    quality = set()
    observed_days = []
    if not 1 <= days <= 366 or (date.max - start).days < days - 1:
        raise ValueError("End date out of range")
    for offset in range(days):
        day = start + timedelta(days=offset)
        try:
            snapshot = chart(folder, period, day, dataset)
        except FileNotFoundError:
            continue
        if snapshot.time_basis != "UNVERIFIED_DST" or not snapshot.quality:
            raise ValueError("Invalid provenance")
        snapshots.append(snapshot.source_sha256)
        sources.update(snapshot.input_sha256)
        quality.add(snapshot.quality)
        observed_days.append(day)
        series.extend(
            x for x in snapshot.candles if through_label is None or x.time <= through_label
        )
    return series, snapshots, sorted(sources), sorted(quality), observed_days


class _ReplayObservation(ClosedObservation):
    # Private to replay. Public rule inputs still require integer tick counts.
    exact_atr: Decimal | None

    def metric_value(self, metric: Metric) -> int | Decimal | None:
        return self.exact_atr if metric == "atr_ticks" else super().metric_value(metric)


def _closed_atrs(
    series: list[Candle], smoothing: Literal["sma_tr", "wilder"], atr_period: int = 14
) -> dict[int, Decimal | None]:
    """Use the portfolio ATR kernel. Restart on gaps and exclude unconfirmed closes."""
    result: dict[int, Decimal | None] = {}
    for _, segment in groupby(
        enumerate(series), key=lambda pair: pair[1].time - pair[0] * PERIODS["H4"]
    ):
        closed = list(segment)[:-1]
        values = atr_series(
            (
                ClosedRange(Decimal(price(b.high)), Decimal(price(b.low)), Decimal(price(b.close)))
                for _, b in closed
            ),
            smoothing=smoothing,
            period=atr_period,
        )
        for (index, _bar), value in zip(closed, values, strict=True):
            result[index] = value
    return result


def trace(
    series: list[Candle],
    period: Frame,
    rules: ResearchRules,
    run_count: int,
    *,
    evaluation_from_label: int | None = None,
    smoothing: Literal["sma_tr", "wilder"] = "sma_tr",
    atr_period: int = 14,
    mitigation: MitigationMode = "wick",
    box_age: int | None = None,
    min_height: Decimal | None = None,
    max_height: Decimal | None = None,
    gap_policy: GapPolicy = "ignore",
    decision_spreads: dict[int, int] | None = None,
    observe: Callable[[StructureState, Decimal | None], None] | None = None,
    run_variant: Literal["A", "B"] = "A",
    geometry: Geometry = "G1",
    trace_box_wait: bool = False,
    run_max_span: int | None = None,
    inside_ref: Literal["immediate_prev", "last_counted"] = "immediate_prev",
    inside_strict: bool = True,
    doji_body_ratio: Decimal = Decimal("0.1"),
) -> tuple[list[HistoricalStep], int, int]:
    if len(series) < 2:
        raise ValueError("At least two successive observations required")
    # Preset must be explicitly selected. Its parameters never change a baseline.
    policy = StructurePolicy(
        RunPolicy(
            run_variant,
            run_count,
            doji_body_ratio,
            inside_ref,
            inside_strict,
            run_max_span,
            None,
            False,
        ),
        geometry,
        gap_policy,
        mitigation,
        box_age,
        min_height,
        max_height,
    )
    state = StructureState()
    past: list[ClosedObservation] = []
    steps: list[HistoricalStep] = []
    gaps = interrupted = 0
    active = False
    atr_by_index = _closed_atrs(series, smoothing, atr_period) if period == "H4" else {}
    prior_closes: list[BarClosed] = []

    state_before_run: dict[datetime, StructureState] = {}

    def pre_run_range(run: RunConfirmed) -> tuple[RunConfirmed | None, PriorRange | None]:
        start = state_before_run[run.started_at]
        opposite = start.last_up if run.direction == "DOWN" else start.last_down
        if opposite is not None:
            return opposite, None
        causal = [row for row in prior_closes if row.times.available_at < run.started_at]
        if not causal:
            return None, None
        return None, PriorRange(
            available_at=causal[-1].times.available_at,
            high=max(row.high_ticks for row in causal),
            low=min(row.low_ticks for row in causal),
        )

    for i, (bar, following) in enumerate(zip(series, series[1:], strict=False)):
        if following.time - bar.time != PERIODS[period]:
            # No assumed session calendar or forward fill. Do not trade across holes.
            gaps += 1
            interrupted += int(active)
            active = False
            state = StructureState()
            past.clear()
            prior_closes.clear()
            state_before_run.clear()
            continue
        # The core uses ordered instants. Use an internal ordinal clock only.
        at = datetime(2000, 1, 1, tzinfo=UTC) + timedelta(seconds=i + 1)
        o, h, low, c = map(price, (bar.open, bar.high, bar.low, bar.close))
        closed = BarClosed(EventTimes(at, at, at), at - timedelta(seconds=1), o, h, low, c)
        prior = state
        if geometry == "G2b":
            state_before_run[at] = prior
        state, events = step_structure(
            state,
            closed,
            policy,
            atr_ticks=atr_by_index.get(i)
            if min_height is not None or max_height is not None
            else None,
            pre_run_range_for=pre_run_range if geometry == "G2b" else None,
            trace_box_wait=trace_box_wait,
        )
        if geometry == "G2b":
            prior_closes.append(closed)
        names = [e.kind for e in events]
        box = state.active
        row = _ReplayObservation(
            exact_atr=atr_by_index.get(i),
            provenance="UNVERIFIED_DST",
            metrics={
                "close_ticks": c,
                "atr_ticks": None,
                "spread_ticks": decision_spreads.get(following.time) if decision_spreads else None,
                "box_height_ticks": box.upper - box.lower if box else None,
            },
            structure={
                "bos": bool({"BOS", "BOS_OPPOSITE"}.intersection(names)),
                "choch": "CHOCH_WARN" in names,
                "mitigation": None if "MITIGATION_AMBIGUOUS" in names else "MITIGATION" in names,
            },
        )
        previous_rows = tuple(past[-64:])
        entry = evaluate_group(rules.entry, row, previous_rows)
        exit_check = evaluate_group(rules.exit, row, previous_rows)
        check = exit_check if active else entry
        short_bos = None
        short_box = prior.active or box
        if (
            short_box is not None
            and short_box.direction == "DOWN"
            and any(event.kind == "BOS" and event.direction == "DOWN" for event in events)
        ):
            lower = (
                prior.active.lower
                if prior.active is not None
                else prior.pending.geometry.lower
                if prior.pending is not None
                else None
            )
            if lower is not None and c < lower:
                short_bos = lower
        action: Literal["ENTER", "EXIT", "HOLD", "WAIT", "MISSING"]
        if evaluation_from_label is not None and bar.time < evaluation_from_label:
            action = "WAIT"
        elif check.outcome == "MISSING":
            action = "MISSING"
        elif check.outcome == "MATCH":
            action = "EXIT" if active else "ENTER"
            active = not active
        else:
            action = "HOLD" if active else "WAIT"
        if observe is not None:
            observe(state, atr_by_index.get(i))
        past.append(row)
        steps.append(
            HistoricalStep(
                close_label_s=bar.time + PERIODS[period],
                next_observed_label_s=following.time,
                open_ticks=o,
                high_ticks=h,
                low_ticks=low,
                close_ticks=c,
                lower_ticks=box.lower if box else None,
                upper_ticks=box.upper if box else None,
                events=names,
                action=action,
                missing=check.missing,
                entry_check=entry,
                exit_check=exit_check,
                short_bos_ticks=short_bos,
                short_box=short_box if short_bos is not None else None,
                active_box=box,
            )
        )
    if not steps:
        raise ValueError("Missing adjacent labels")
    return steps, gaps, interrupted


def history(root: Path, key: UUID, rules: ResearchRules, body: HistoryRequest) -> HistoryReport:
    period: Frame = "H4" if body.dataset == "xchief-h4-native" else "M1"
    if period == "M1" and body.days != 1:
        raise ValueError("M1 replay is limited to one file")
    series, snapshots, sources, quality, _ = collect(
        root,
        body.dataset,
        body.start,
        body.days,
        body.through_label,
    )
    steps, gaps, interrupted = trace(series, period, rules, body.run_count)
    report = HistoryReport(
        strategy=key,
        request=body,
        rules=rules,
        timeframe=period,
        quality=quality,
        snapshots=snapshots,
        source_hashes=sources,
        trace_sha256="",
        steps=steps,
        gap_reset_count=gaps,
        interrupted_positions=interrupted,
    )
    report.trace_sha256 = hashlib.sha256(
        json.dumps(
            report.model_dump(mode="json", exclude={"trace_sha256"}),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return report

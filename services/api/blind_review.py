"""Prepare owner-only H4/H1 review cuts from immutable xChief history."""

import hashlib
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from services.api.owner_chart import PERIODS, Candle, chart

PERIOD = PERIODS["H4"]
HOUR = PERIODS["H1"]
WINDOW = 4
CONTEXT = 12


class ReviewCut(BaseModel):
    cut_sha256: str
    version: Literal[3] = 3
    dataset: Literal["xchief-h4-native"] = "xchief-h4-native"
    time_basis: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    decision_label: int
    candles: tuple[Candle, ...]
    h4_context: tuple[Candle, ...] = ()
    snapshot_sha256: tuple[str, ...]
    input_sha256: tuple[str, ...]
    h1_candles: tuple[Candle, ...]
    h1_input_sha256: tuple[str, ...]
    h1_status: Literal["COMPLETE", "INCOMPLETE"]
    h1_method: Literal["NATIVE_H1", "NATIVE_M1_AGGREGATION", "MIXED"] | None
    historical_availability: None = None
    price_step: Literal["0.01"] = "0.01"


type Hour = tuple[Candle, str, Literal["NATIVE_H1", "NATIVE_M1_AGGREGATION"]]


def _read_bars(rows: Sequence[Sequence[int | float]], period: int) -> dict[int, Candle]:
    bars: dict[int, Candle] = {}
    for row in rows:
        stamp, op, hi, lo, cl, *_ = row
        if type(stamp) is not int or stamp % period or stamp in bars:
            raise ValueError("Invalid xChief history label")
        bars[stamp] = Candle(time=stamp, open=op, high=hi, low=lo, close=cl)
    return bars


def _aggregate(bars: Sequence[Candle]) -> Candle:
    return Candle(
        time=bars[0].time,
        open=bars[0].open,
        high=max(bar.high for bar in bars),
        low=min(bar.low for bar in bars),
        close=bars[-1].close,
    )


def _review_hours(sources: Sequence[Path]) -> dict[int, Hour]:
    hours: dict[int, Hour] = {}
    for path in sources:
        raw = path.read_bytes()
        source = json.loads(raw.decode("utf-8-sig"))
        digest = hashlib.sha256(raw).hexdigest()
        h4 = _read_bars(source["h4"], PERIOD)
        if not h4:
            continue
        if source.get("h1"):
            method: Literal["NATIVE_H1", "NATIVE_M1_AGGREGATION"] = "NATIVE_H1"
            candidates = _read_bars(source["h1"], HOUR)
        else:
            method = "NATIVE_M1_AGGREGATION"
            minutes = _read_bars(source.get("m1", []), 60)
            candidates = {
                start: _aggregate([minutes[t] for t in range(start, start + HOUR, 60)])
                for start in range(min(h4), max(h4) + PERIOD, HOUR)
                if all(t in minutes for t in range(start, start + HOUR, 60))
            }
        for start, parent in h4.items():
            stamps = range(start, start + PERIOD, HOUR)
            if not all(stamp in candidates for stamp in stamps):
                continue
            children = [candidates[stamp] for stamp in stamps]
            if _aggregate(children) != parent:
                continue
            for bar in children:
                existing = hours.get(bar.time)
                if existing is not None and existing[0] != bar:
                    raise ValueError("Conflicting H1 evidence for this feed")
                if existing is None or method == "NATIVE_H1":
                    hours[bar.time] = (bar, digest, method)
    return hours


def build_review_cuts(
    root: Path, count: int = 10, *, history_sources: Sequence[Path] = (), archive_pr12: bool = False
) -> tuple[ReviewCut, ...]:
    if not 1 <= count <= 10:
        raise ValueError("The initial review supports up to ten cuts")
    cohort = root / "xchief-h4-native"
    if cohort.is_symlink() or not cohort.resolve().is_relative_to(root.resolve()):
        raise ValueError("Unexpected chart storage")
    days_root = cohort / "XAUUSD.p" / "H4"
    if not days_root.resolve().is_relative_to(cohort.resolve()):
        raise ValueError("Unexpected H4 storage")
    observations: list[tuple[Candle, str, tuple[str, ...]]] = []
    for day in sorted(days_root.iterdir()):
        if not day.is_dir():
            continue
        snap = chart(cohort, "H4", date.fromisoformat(day.name), "xchief-h4-native")
        observations.extend(
            (bar, snap.source_sha256, tuple(snap.input_sha256)) for bar in snap.candles
        )

    hours = _review_hours(history_sources)
    ready: list[ReviewCut] = []
    incomplete: list[ReviewCut] = []
    offset = 0
    while offset + WINDOW < len(observations) and len(ready) < count:
        sample = observations[offset : offset + WINDOW + 1]
        if not all(
            right[0].time - left[0].time == PERIOD
            for left, right in zip(sample, sample[1:], strict=False)
        ):
            offset += 1
            continue
        display = tuple(bar for bar, _, _ in sample[:-1])
        cutoff = sample[-1][0].time
        earlier = observations[max(0, offset - CONTEXT) : offset]
        # A nearby archive can include a weekend. An unrelated archive months away is not context.
        context = (
            earlier
            if archive_pr12
            else [row for row in earlier if display[0].time - row[0].time <= 72 * HOUR]
        )
        lineage = context + sample
        matched: list[Hour] = []
        for parent, _, sources in sample[:-1]:
            stamps = range(parent.time, parent.time + PERIOD, HOUR)
            if all(stamp in hours and hours[stamp][1] in sources for stamp in stamps):
                children = [hours[stamp] for stamp in stamps]
                if _aggregate([bar for bar, _, _ in children]) == parent:
                    matched.extend(children)
        methods = {method for _, _, method in matched}
        complete = len(matched) == WINDOW * PERIOD // HOUR
        cut = ReviewCut(
            cut_sha256="",
            decision_label=cutoff,
            candles=display,
            h4_context=tuple(bar for bar, _, _ in context),
            snapshot_sha256=tuple(sorted({digest for _, digest, _ in lineage})),
            input_sha256=tuple(sorted({digest for _, _, inputs in lineage for digest in inputs})),
            h1_candles=tuple(bar for bar, _, _ in matched),
            h1_input_sha256=tuple(sorted({digest for _, digest, _ in matched})),
            h1_status="COMPLETE" if complete else "INCOMPLETE",
            h1_method=next(iter(methods)) if len(methods) == 1 else "MIXED" if methods else None,
        )
        metadata = cut.model_dump(mode="json", exclude={"cut_sha256"})
        if archive_pr12:
            metadata["context_h4"] = metadata.pop("h4_context")
            del metadata["price_step"]
        identity = hashlib.sha256(
            json.dumps(
                metadata,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        target = ready if complete else incomplete
        target.append(cut.model_copy(update={"cut_sha256": identity}))
        offset += WINDOW if complete or not history_sources else 1
    selected = ready[:count]
    for cut in incomplete:
        if len(selected) == count:
            break
        if all(
            cut.decision_label <= other.candles[0].time
            or cut.candles[0].time >= other.decision_label
            for other in selected
        ):
            selected.append(cut)
    return tuple(sorted(selected, key=lambda item: item.decision_label))

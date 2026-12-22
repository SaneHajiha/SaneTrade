"""Prepare owner-only H4 review cuts from immutable xChief snapshots."""

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from services.api.owner_chart import PERIODS, Candle, chart

PERIOD = PERIODS["H4"]
WINDOW = 5


class ReviewCut(BaseModel):
    cut_sha256: str
    version: Literal[1] = 1
    dataset: Literal["xchief-h4-native"] = "xchief-h4-native"
    time_basis: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    decision_label: int
    candles: tuple[Candle, ...]
    snapshot_sha256: tuple[str, ...]
    input_sha256: tuple[str, ...]


def build_review_cuts(root: Path, count: int = 10) -> tuple[ReviewCut, ...]:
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

    cuts: list[ReviewCut] = []
    offset = 0
    while offset + WINDOW < len(observations) and len(cuts) < count:
        sample = observations[offset : offset + WINDOW + 1]
        if not all(
            right[0].time - left[0].time == PERIOD
            for left, right in zip(sample, sample[1:], strict=False)
        ):
            offset += 1
            continue
        # The following opening label witnesses the cutoff. Its OHLC is excluded.
        cut = ReviewCut(
            cut_sha256="",
            decision_label=sample[-1][0].time,
            candles=tuple(bar for bar, _, _ in sample[:-1]),
            snapshot_sha256=tuple(sorted({digest for _, digest, _ in sample})),
            input_sha256=tuple(sorted({digest for _, _, inputs in sample for digest in inputs})),
        )
        identity = hashlib.sha256(
            json.dumps(
                cut.model_dump(mode="json", exclude={"cut_sha256"}),
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        cuts.append(cut.model_copy(update={"cut_sha256": identity}))
        offset += WINDOW
    return tuple(cuts)

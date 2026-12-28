"""Metadata-only view of reviewed canonical lake chunks."""

from calendar import monthrange
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from packages.data.lake import verified_chunk
from services.api.owner_chart import PERIODS, Frame, chart

type ResearchDataset = Literal["xchief-h4-native", "xchief-m1-derived"]


class DailyResearchCoverage(BaseModel):
    day: date
    status: Literal["AVAILABLE", "MISSING", "REJECTED"]
    candles: int | None = None
    missing_slots: int | None = None


class ResearchCoverage(BaseModel):
    dataset: ResearchDataset
    timeframe: Frame
    time_basis: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    valid_snapshots: int
    rejected_snapshots: int
    candles: int
    missing_slots_inside_snapshots: int
    snapshot_days: list[date]
    days: list[DailyResearchCoverage]


def research_month(root: Path, year: int, month: int) -> list[ResearchCoverage]:
    return research_range(root, date(year, month, 1), date(year, month, monthrange(year, month)[1]))


def research_range(root: Path, start: date, end: date) -> list[ResearchCoverage]:
    span = (end - start).days + 1
    if not 1 <= span <= 366:
        raise ValueError("Invalid archive range")
    pairs: tuple[tuple[ResearchDataset, Frame], ...] = (
        ("xchief-h4-native", "H4"),
        ("xchief-m1-derived", "M1"),
    )
    records = []
    for dataset, frame in pairs:
        verified: list[date] = []
        daily: list[DailyResearchCoverage] = []
        rejected = candles = missing = 0
        dataset_root = root / dataset
        for day in range(span):
            stamp = start + timedelta(days=day)
            # Missing calendar days are not classified as broker outages.
            directory = dataset_root / "XAUUSD.p" / frame / stamp.isoformat()
            if not directory.exists():
                daily.append(DailyResearchCoverage(day=stamp, status="MISSING"))
                continue
            try:
                if not dataset_root.resolve().is_relative_to(root.resolve()):
                    raise ValueError("Invalid dataset directory")
                snapshot = chart(dataset_root, frame, stamp, dataset)
            except (OSError, ValueError):
                rejected += 1
                daily.append(DailyResearchCoverage(day=stamp, status="REJECTED"))
                continue
            verified.append(stamp)
            candles += len(snapshot.candles)
            times = [candle.time for candle in snapshot.candles]
            gaps = (times[-1] - times[0]) // PERIODS[frame] + 1 - len(times)
            missing += gaps
            daily.append(
                DailyResearchCoverage(
                    day=stamp, status="AVAILABLE", candles=len(times), missing_slots=gaps
                )
            )
        records.append(
            ResearchCoverage(
                dataset=dataset,
                timeframe=frame,
                valid_snapshots=len(verified),
                rejected_snapshots=rejected,
                candles=candles,
                snapshot_days=verified,
                missing_slots_inside_snapshots=missing,
                days=daily,
            )
        )
    return records


class ChunkSummary(BaseModel):
    chunk_id: UUID
    origin: Literal["SYNTHETIC", "RECORDED"]
    tier: Literal["T0", "T1", "T2"] | None
    feed_id: str
    rows: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    first_ts: datetime
    last_ts: datetime
    gaps: tuple[str, ...]
    quality_flags: tuple[str, ...]


class Coverage(BaseModel):
    first_ts: datetime | None
    last_ts: datetime | None
    rows: int


class ChunkPage(BaseModel):
    chunks: list[ChunkSummary]
    page_coverage: Coverage
    rejected_chunks: int
    page: int
    has_more: bool


def describe_month(root: Path, year: int, month: int, page: int, size: int) -> ChunkPage:
    directory = root / f"{year:04d}" / f"{month:02d}"
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError("Month path escaped the lake")
    start = (page - 1) * size
    manifests = sorted(directory.glob("*.json"))
    chunks = []
    rejected = 0
    for path in manifests[start : start + size]:
        try:
            _, record = verified_chunk(root, path)
            chunks.append(ChunkSummary.model_validate({**record, "chunk_id": path.stem}))
        except (OSError, ValueError, KeyError):
            rejected += 1
    return ChunkPage(
        chunks=chunks,
        page_coverage=Coverage(
            first_ts=min((chunk.first_ts for chunk in chunks), default=None),
            last_ts=max((chunk.last_ts for chunk in chunks), default=None),
            rows=sum(chunk.rows for chunk in chunks),
        ),
        rejected_chunks=rejected,
        page=page,
        has_more=len(manifests) > start + size,
    )

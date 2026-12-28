"""Metadata-only view of reviewed canonical lake chunks."""

from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from packages.data.lake import verified_chunk
from services.api.owner_chart import PERIODS, Frame, chart

type ResearchDataset = Literal["xchief-h4-native", "xchief-m1-derived"]
DATASETS: tuple[tuple[ResearchDataset, Frame], ...] = (
    ("xchief-h4-native", "H4"),
    ("xchief-m1-derived", "M1"),
)
# xChief notice for all XAUUSD variants. This is a closure label, never a data receipt.
NOTICE = "https://www.xchief.com/about/news/trading-winter-holiday-12-2026/"
GOLD_CLOSED = frozenset(
    (
        date(2026, 12, 25),
        date(2026, 12, 26),
        date(2026, 12, 27),
        date(2027, 1, 1),
        date(2027, 1, 2),
        date(2027, 1, 3),
    )
)


class DailyResearchCoverage(BaseModel):
    day: date
    status: Literal["AVAILABLE", "MISSING", "REJECTED", "MARKET_CLOSED"]
    closure_source: str | None = None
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
    records = []
    for dataset, frame in DATASETS:
        verified: list[date] = []
        daily: list[DailyResearchCoverage] = []
        rejected = candles = missing = 0
        dataset_root = root / dataset
        for day in range(span):
            stamp = start + timedelta(days=day)
            # Missing calendar days are not classified as broker outages.
            directory = dataset_root / "XAUUSD.p" / frame / stamp.isoformat()
            if not directory.exists():
                closed = stamp in GOLD_CLOSED
                daily.append(
                    DailyResearchCoverage(
                        day=stamp,
                        status="MARKET_CLOSED" if closed else "MISSING",
                        closure_source=NOTICE if closed else None,
                    )
                )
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


class ArchiveMonth(BaseModel):
    year: int
    month: int
    h4_days_indexed: int = 0
    m1_days_indexed: int = 0
    canonical_manifests: int = 0


class ArchiveInventory(BaseModel):
    canonical_configured: bool
    research_configured: bool
    months: list[ArchiveMonth]
    native_h4_dates: list[date]
    derived_m1_dates: list[date]


def _children(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [child for child in root.iterdir() if not child.is_symlink()]


def _research_days(root: Path, dataset: ResearchDataset, frame: Frame) -> list[date]:
    base = root
    for part in (dataset, "XAUUSD.p", frame):
        base /= part
        if base.is_symlink():
            return []
    days = []
    for path in _children(base):
        if not path.is_dir() or not any(
            f.is_file() for f in _children(path) if f.suffix == ".json"
        ):
            continue
        try:
            stamp = date.fromisoformat(path.name)
        except ValueError:
            continue
        if stamp.isoformat() == path.name:
            days.append(stamp)
    return sorted(days, reverse=True)


def archive_inventory(canonical: Path | None, research: Path | None) -> ArchiveInventory:
    counts: dict[tuple[int, int], int] = {}
    if canonical is not None:
        for parent in _children(canonical):
            if len(parent.name) != 4 or not parent.name.isascii() or not parent.name.isdecimal():
                continue
            year = int(parent.name)
            if not 1970 <= year <= 9999:
                continue
            for child in _children(parent):
                if len(child.name) != 2 or not child.name.isascii() or not child.name.isdecimal():
                    continue
                month = int(child.name)
                if not 1 <= month <= 12:
                    continue
                count = sum(f.is_file() and f.suffix == ".json" for f in _children(child))
                if count:
                    counts[year, month] = count
    h4 = _research_days(research, "xchief-h4-native", "H4") if research is not None else []
    m1 = _research_days(research, "xchief-m1-derived", "M1") if research is not None else []
    m4, m1_count = (Counter((d.year, d.month) for d in series) for series in (h4, m1))
    return ArchiveInventory(
        canonical_configured=canonical is not None and canonical.is_dir(),
        research_configured=research is not None and research.is_dir(),
        months=[
            ArchiveMonth(
                year=year,
                month=month,
                h4_days_indexed=m4[year, month],
                m1_days_indexed=m1_count[year, month],
                canonical_manifests=counts.get((year, month), 0),
            )
            for year, month in sorted(counts.keys() | m4.keys() | m1_count.keys(), reverse=True)
        ],
        native_h4_dates=h4[:730],
        derived_m1_dates=m1[:730],
    )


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

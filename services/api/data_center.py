"""Metadata-only view of reviewed canonical lake chunks."""

from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from packages.data.lake import verified_chunk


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

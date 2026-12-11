"""Immutable UTC monthly Parquet chunks and verified range reads."""

import errno
import hashlib
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from shutil import disk_usage
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import uuid4

import duckdb
import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

from packages.data.timebase import utc

SCHEMA = pa.schema(
    [
        ("event_time", pa.timestamp("us", tz="UTC")),
        ("bid_ticks", pa.int64()),
        ("ask_ticks", pa.int64()),
    ]
)


@dataclass(frozen=True)
class Provenance:
    origin: Literal["SYNTHETIC", "RECORDED"]
    tier: Literal["T0", "T1", "T2"] | None
    feed_id: str
    terminal_build: str | None = None
    server_offset_table_id: str | None = None
    gaps: tuple[str, ...] = ()
    quality_flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.origin == "SYNTHETIC") != (self.tier is None):
            raise ValueError("Synthetic chunks must not claim evidence tiers")
        if not self.feed_id.strip():
            raise ValueError("A feed identifier is required")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_chunk(
    root: Path, table: pa.Table, source: Provenance, *, min_free_bytes: int = 0
) -> Path:
    if min_free_bytes < 0:
        raise ValueError("The storage reserve cannot be negative")
    if table.num_rows == 0 or not table.schema.equals(SCHEMA):
        raise ValueError("Empty partition or invalid tick schema")
    if any(column.null_count for column in table.columns):
        raise ValueError("Ticks must have event times and prices")
    table = table.sort_by("event_time")
    first = table["event_time"][0].as_py()
    last = table["event_time"][-1].as_py()
    if (first.year, first.month) != (last.year, last.month):
        raise ValueError("Chunk must fit within a UTC calendar month")
    relative = Path(f"{first.year:04d}", f"{first.month:02d}", f"{uuid4()}.parquet")
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if min_free_bytes and disk_usage(target.parent).free < min_free_bytes:
        raise OSError(errno.ENOSPC, "Configured lake storage reserve breached")
    manifest = target.with_suffix(".json")
    temporary = target.with_suffix(".partial")
    try:
        pq.write_table(table, temporary, compression="zstd")  # type: ignore[no-untyped-call]
        record = {
            "schema_version": 1,
            "path": relative.as_posix(),
            "sha256": digest(temporary),
            "rows": table.num_rows,
            "first_ts": first.isoformat(),
            "last_ts": last.isoformat(),
            **asdict(source),
        }
        os.replace(temporary, target)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, suffix=".partial", delete=False
        ) as handle:
            pending = Path(handle.name)
            try:
                json.dump(record, handle, sort_keys=True)
                handle.close()
                os.replace(pending, manifest)
            finally:
                pending.unlink(missing_ok=True)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        temporary.unlink(missing_ok=True)
    return manifest


def verified_chunk(root: Path, manifest: Path) -> tuple[Path, dict[str, object]]:
    base = root.resolve()
    manifest = manifest.resolve()
    if not manifest.is_relative_to(base):
        raise ValueError("Manifest path escaped the lake")
    record = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError("Invalid manifest object")
    relative = record["path"]
    if not isinstance(relative, str):
        raise ValueError("Invalid manifest data path")
    candidate = (base / relative).resolve()
    if not candidate.is_relative_to(base) or candidate.with_suffix(".json") != manifest:
        raise ValueError("Invalid manifest data path")
    if record["schema_version"] != 1 or digest(candidate) != record["sha256"]:
        raise ValueError("Manifest checksum or version mismatch")
    schema = pq.read_schema(candidate)  # type: ignore[no-untyped-call]
    metadata = pq.read_metadata(candidate)  # type: ignore[no-untyped-call]
    if not schema.equals(SCHEMA) or metadata.num_rows != record["rows"]:
        raise ValueError("Manifest metadata mismatch")
    return candidate, record


def verified_file(root: Path, manifest: Path) -> Path:
    return verified_chunk(root, manifest)[0]


def read_range(
    root: Path,
    manifest: Path,
    start: datetime,
    stop: datetime,
    reader: Literal["duckdb", "polars"] = "duckdb",
) -> pl.DataFrame:
    start, stop = utc(start), utc(stop)
    if start >= stop:
        raise ValueError("Expected a nonempty half-open range")
    path = verified_file(root, manifest)
    if reader == "duckdb":
        with duckdb.connect() as conn:
            result: pl.DataFrame = conn.execute(
                """SELECT * FROM read_parquet(?) WHERE event_time >= ? AND event_time < ?
                   ORDER BY event_time, bid_ticks, ask_ticks""",
                [str(path), start, stop],
            ).pl()
            return result
    return (
        pl.scan_parquet(path)
        .filter((pl.col("event_time") >= start) & (pl.col("event_time") < stop))
        .sort(["event_time", "bid_ticks", "ask_ticks"])
        .collect()
    )

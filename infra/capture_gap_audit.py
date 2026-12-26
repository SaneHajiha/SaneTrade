"""Private receipt continuity and multiplicity comparison on one read-only spool."""

import argparse
import hashlib
import json
import sqlite3
import struct
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

TICK = struct.Struct("<qdddQqId")
RECEIPT_LIMIT_SECONDS = 180
SEVEN_DAYS_SECONDS = 7 * 86400


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    payload: bytes


def comparison(before: Window, after: Window) -> dict:
    start, end = max(before.start, after.start), min(before.end, after.end)
    if start > end:
        return {"status": "NO_SHARED_REQUEST_WINDOW", "missing_tick_count": None}

    def counts(window: Window) -> Counter[bytes]:
        if len(window.payload) % TICK.size:
            raise ValueError("Invalid MT5 tick width")
        # Identity uses every original byte and the timestamp millisecond. Count inside each
        # observation independently so overlapping requests do not create extra multiplicity.
        return Counter(
            window.payload[offset : offset + TICK.size]
            for offset in range(0, len(window.payload), TICK.size)
            if start <= TICK.unpack_from(window.payload, offset)[5] // 1000 <= end
        )

    first, second = counts(before), counts(after)
    return {
        "status": "COMPARED_SHARED_REQUEST_WINDOW",
        "shared_from_label": start,
        "shared_through_label": end,
        "before_ticks": first.total(),
        "after_ticks": second.total(),
        "common_ticks": (first & second).total(),
        "before_only_ticks": (first - second).total(),
        "after_only_ticks": (second - first).total(),
        "repeated_before": first.total() - len(first),
        "repeated_after": second.total() - len(second),
        "missing_tick_count": None,
    }


def _window(db: sqlite3.Connection, seq: int) -> Window:
    row = db.execute(
        "select manifest,payload,sha256 from batches where id=?",
        (seq,),
    ).fetchone()
    if row is None:
        raise ValueError("Missing selected evidence batch")
    manifest, payload, expected = row
    meta = json.loads(manifest)
    start, end = meta.get("from_server_label_s"), meta.get("through_server_label_s")
    if (
        meta["quality_status"] != "CAPTURED"
        or type(start) is not int
        or type(end) is not int
        or not 0 <= end - start < 120
        or len(payload) != TICK.size * meta["rows"]
        or hashlib.sha256(manifest.encode() + b"\0" + payload).hexdigest() != expected
        or hashlib.sha256(payload).hexdigest() != meta["payload_sha256"]
    ):
        raise ValueError("Selected evidence batch failed validation")
    return Window(start, end, payload)


def receipt_segments(db: sqlite3.Connection) -> dict:
    rows = db.execute(
        "select id,json_extract(manifest,'$.received_at_utc') from batches order by id"
    )
    run_start = previous = None
    newest = longest = None
    breaks = 0
    for seq, raw in rows:
        stamp = datetime.fromisoformat(raw)
        if stamp.tzinfo is None:
            raise ValueError("Receipt requires explicit UTC")
        if (
            run_start is None
            or previous is None
            or seq != previous[0] + 1
            or not 0 <= (stamp - previous[1]).total_seconds() <= RECEIPT_LIMIT_SECONDS
        ):
            run_start = stamp
            breaks += previous is not None
        newest = (run_start, stamp)
        if longest is None or stamp - run_start > longest[1] - longest[0]:
            longest = newest
        previous = (seq, stamp)
    if longest is None or newest is None:
        raise ValueError("Empty receipt history")
    return {
        "receipt_breaks": breaks,
        "receipt_limit_seconds": RECEIPT_LIMIT_SECONDS,
        "longest_receipt_run_utc": [stamp.isoformat() for stamp in longest],
        "latest_receipt_run_utc": [stamp.isoformat() for stamp in newest],
        "longest_receipt_seconds": (longest[1] - longest[0]).total_seconds(),
        "latest_receipt_seconds": (newest[1] - newest[0]).total_seconds(),
        "additional_seconds_if_latest_run_persists": max(
            0, SEVEN_DAYS_SECONDS - (newest[1] - newest[0]).total_seconds()
        ),
        "qualified_g1_seconds": None,
    }


def audit(
    path: Path, *, pre_recent: int, post_recent: int, pre_backfill: int, post_backfill: int
) -> dict:
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        recent_before = _window(db, pre_recent)
        recent_after = _window(db, post_recent)
        earlier = _window(db, pre_backfill)
        later = _window(db, post_backfill)
        # A later backfill request is only a witness for the earlier recent interval if their
        # request ranges intersect. This count does not imply a complete broker tick sequence.
        later_witnesses = db.execute(
            """select count(*) from batches where id>=?
            and json_extract(manifest,'$.source.lane')='backfill'
            and json_extract(manifest,'$.quality_status')='CAPTURED'
            and json_extract(manifest,'$.from_server_label_s')<=?
            and json_extract(manifest,'$.through_server_label_s')>=?""",
            (post_recent, recent_before.end, recent_before.start),
        ).fetchone()[0]
        return {
            "time_basis": "UNVERIFIED_DST",
            "recent": comparison(recent_before, recent_after),
            "recent_before_backfill_witnesses": later_witnesses,
            "backfill": comparison(earlier, later),
            "receipt_segments": receipt_segments(db),
            "missing_tick_count": None,
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("pre_recent", type=int)
    cli.add_argument("post_recent", type=int)
    cli.add_argument("pre_backfill", type=int)
    cli.add_argument("post_backfill", type=int)
    args = cli.parse_args()
    print(
        json.dumps(
            audit(
                args.snapshot,
                pre_recent=args.pre_recent,
                post_recent=args.post_recent,
                pre_backfill=args.pre_backfill,
                post_backfill=args.post_backfill,
            )
        )
    )

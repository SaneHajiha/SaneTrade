"""Private, read-only capture audit. Never project quotes or account identifiers."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

if __package__:
    from infra.raw_replication import MT5_DTYPE, MT5_TICK, digest, require_utc
else:
    from raw_replication import MT5_DTYPE, MT5_TICK, digest, require_utc


def audit(db, count=256):
    if not 1 <= count <= 2048:
        raise ValueError("Invalid sample limit")
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    try:
        table = (
            "observations"
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='observations'").fetchone()
            else "batches"
        )
        high = db.execute(f"SELECT max(id) FROM {table}").fetchone()[0] or 0  # noqa: S608
        if not high:
            raise ValueError("Empty store")
        cursor = previous = prior_time = None
        last_tick = {}
        status = Counter()
        lanes = Counter()
        gaps = []
        skipped = 0
        unresolved = 0
        recovered = 0
        overlap = Counter()
        extra = identical = excluded = rows = 0
        verified = 0
        last_error = False
        for seq, encoded, payload, checksum in db.execute(
            f"SELECT id,manifest,payload,sha256 FROM {table} WHERE id>? ORDER BY id",  # noqa: S608
            (max(high - count, 0),),
        ):
            if digest(encoded.encode() + b"\0" + payload) != checksum:
                raise ValueError("Envelope checksum mismatch")
            meta = json.loads(encoded)
            if (
                digest(payload) != meta["payload_sha256"]
                or meta["source_time_status"] != "UNVERIFIED_DST"
            ):
                raise ValueError("Untrusted raw metadata")
            if previous is not None:
                skipped += seq - previous - 1
            previous = seq
            verified += 1
            quality = meta["quality_status"]
            if quality not in ("CAPTURED", "EMPTY_UNVERIFIED", "CLOCK_REGRESSION", "SOURCE_ERROR"):
                raise ValueError("Unknown quality")
            status[quality] += 1
            lane = meta["source"].get("lane", "legacy")
            if lane not in ("recent", "backfill", "legacy", "contiguous"):
                raise ValueError("Unknown lane")
            lanes[lane] += 1
            receipt = require_utc(meta["received_at_utc"])
            if prior_time is not None:
                delta = (receipt - prior_time).total_seconds()
                if delta > 180 or delta < 0:
                    gaps.append([seq, delta])
            prior_time = receipt
            if lane == "recent" and meta.get("cursor") is not None:
                raise ValueError("Recent lane moved the recovery cursor")
            start = meta.get("from_server_label_s")
            stop = meta.get("through_server_label_s")
            if meta.get("cursor") is not None:
                if cursor is not None and (start > cursor + 1 or stop < cursor):
                    unresolved += 1
                cursor = meta["cursor"]
            if quality != "CAPTURED":
                last_error = last_error or quality == "SOURCE_ERROR"
                continue
            if last_error:
                recovered += 1
                last_error = False
            if meta["dtype"] != MT5_DTYPE or len(payload) != meta["rows"] * MT5_TICK.size:
                raise ValueError("Unknown row encoding")
            local = Counter()
            for pos in range(0, len(payload), MT5_TICK.size):
                raw = payload[pos : pos + MT5_TICK.size]
                quote_ms = MT5_TICK.unpack(raw)[5]
                if not start <= quote_ms // 1000 <= stop:
                    excluded += 1
                    continue
                rows += 1
                if rows > 1500000:
                    raise ValueError("Reduce sample size")
                local[raw] += 1
                last_tick[lane] = dict(server_label_ms=quote_ms, received_utc=receipt.isoformat())
            for key, amount in local.items():
                identical += amount - 1
                extra += min(overlap[key], amount)
                overlap[key] = max(overlap[key], amount)
        if table == "batches":
            state, stamp, transfer = db.execute(
                "SELECT capture_state,capture_utc,transfer_utc FROM replication_status"
            ).fetchone()
        else:
            state, stamp = db.execute("SELECT state,received_utc FROM collector_health").fetchone()
            transfer = None
        if state not in ("CONNECTED", "DISCONNECTED", "PERMISSION_BLOCKED", "UNKNOWN"):
            raise ValueError("Unknown collector state")
        return dict(
            checksums=verified,
            through_id=high,
            missing_sequence_ids=skipped,
            batches=status,
            lanes=lanes,
            receipt_gap_or_regression=gaps,
            heartbeat=state,
            heartbeat_utc=require_utc(stamp).isoformat() if stamp else None,
            transfer_utc=require_utc(transfer).isoformat() if transfer else None,
            last_tick=last_tick,
            window_discontinuities=unresolved,
            contiguous_cursor=cursor,
            nonempty_after_error=recovered,
            rows_in_window=rows,
            overlapping_copies_estimate=extra,
            within_batch_repeats_retained=identical,
            outside_window_retained=excluded,
            quality="UNVERIFIED_DST",
            canonical=False,
        )
    finally:
        db.rollback()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("store", type=Path)
    parser.add_argument("--count", type=int, default=256)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.store.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    ) as conn:
        print(json.dumps(audit(conn, args.count)))

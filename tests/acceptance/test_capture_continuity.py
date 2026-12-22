"""SYNTHETIC continuity snapshots with holes, recovery and corrupt envelopes."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from infra.capture_continuity import inspect_snapshot
from infra.raw_replication import MT5_DTYPE, MT5_TICK, SOURCE, digest

T = datetime(2026, 1, 1, tzinfo=UTC)


def store(path, rows):
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE batches(id INTEGER PRIMARY KEY,manifest TEXT,payload BLOB,sha256 TEXT)"
        )
        for seq, offset, quality, start, ticks in rows:
            payload = b"".join(MT5_TICK.pack(s, 1.0, 2.0, 0.0, 0, s * 1000, 1, 0.0) for s in ticks)
            doc = dict(
                source=dict(SOURCE, lane="backfill"),
                version=1,
                quality_status=quality,
                received_at_utc=(T + timedelta(seconds=offset)).isoformat(),
                source_time_status="UNVERIFIED_DST",
                event_time_utc=None,
                from_server_label_s=start,
                through_server_label_s=start + 1 if start else None,
                payload_sha256=digest(payload),
                dtype=MT5_DTYPE,
                rows=len(ticks),
            )
            raw = json.dumps(doc)
            db.execute(
                "INSERT INTO batches VALUES(?,?,?,?)",
                (seq, raw, payload, digest(raw.encode() + b"\0" + payload)),
            )
    db.close()


def test_only_subsequent_in_range_ticks_witness_partial_recovery(tmp_path):
    p = tmp_path / "synthetic.db"
    store(
        p,
        [
            (1, 0, "CAPTURED", 100, [100]),
            (2, 1, "SOURCE_ERROR", 100, []),
            (4, 200, "CAPTURED", 101, [101, 101, 103]),
            (5, 201, "EMPTY_UNVERIFIED", 100, []),
            (6, 200, "CAPTURED", 100, [102]),
            (7, 202, "SOURCE_ERROR", None, []),
        ],
    )
    before = digest(p.read_bytes())
    a = inspect_snapshot(p, T + timedelta(seconds=400))
    assert a["missing_ids"] == [[3, 3]]
    assert [g["reason"] for g in a["receipt_anomalies"]] == [
        "RECEIPT_GAP",
        "REGRESSION",
        "STALE_AT_SNAPSHOT",
    ]
    gap = a["receipt_anomalies"][0]
    assert gap["before_context"]["request_start_label"] == 100
    assert gap["after_context"]["request_start_label"] == 101
    assert gap["before_context"]["received_at_utc"] == (T + timedelta(seconds=1)).isoformat()
    assert gap["market_utc"] is None and gap["market_reason"] == "UNVERIFIED_DST"
    first, second, third, last = a["uncertain"]
    assert first["seconds_with_later_ticks"] == 1 and first["newest_witness_id"] == 4
    assert second["revisit"] == "NO_LATER_TICK_OBSERVED"
    assert third["reason"] == "NO_IN_WINDOW_TICK"
    assert last["revisit"] == "NO_WINDOW"
    assert a["missing_tick_count"] is None and a["acceptance"] is None and not a["canonical"]
    assert digest(p.read_bytes()) == before


def test_missing_prefix_and_reject_corruption(tmp_path):
    p = tmp_path / "synthetic.db"
    store(p, [(3, 0, "CAPTURED", 100, [100, 100])])
    a = inspect_snapshot(p, T + timedelta(seconds=180))
    assert a["missing_ids"] == [[1, 2]] and not a["receipt_anomalies"]
    with sqlite3.connect(p) as db:
        db.execute("UPDATE batches SET sha256='bad'")
    db.close()
    with pytest.raises(ValueError, match="checksum"):
        inspect_snapshot(p, T)

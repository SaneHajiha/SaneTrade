import base64
import json
import sqlite3
from pathlib import Path

import pytest

from infra.raw_replication import checkpoint, digest, ingest, initialize

NOW = "2026-03-16T12:00:00+00:00"


def synthetic_row(seq: int, payload: bytes = b"SYNTHETIC duplicates duplicates") -> dict:
    manifest = json.dumps(
        {
            "version": 1,
            "source_time_status": "UNVERIFIED_DST",
            "event_time_utc": None,
            "source": {"broker": "xChief", "mode": "demo", "symbol": "XAUUSD.p"},
            "rows": 2,
            "received_at_utc": NOW,
            "payload_sha256": digest(payload),
        }
    )
    return {
        "seq": seq,
        "manifest": manifest,
        "payload": base64.b64encode(payload).decode(),
        "checksum": digest(manifest.encode() + b"\0" + payload),
    }


def send(db, *rows):
    return ingest(
        db,
        {
            "batches": list(rows),
            "health": {"state": "CONNECTED", "utc": NOW, "free_bytes": 4_000_000_000},
        },
        transfer_at=NOW,
    )


def test_synthetic_replication_restart_and_replay(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.db"
    first, second = synthetic_row(1), synthetic_row(2)
    db = sqlite3.connect(path)
    initialize(db)
    assert send(db, first, second) == (2, second["checksum"])
    db.close()
    db = sqlite3.connect(path)
    assert send(db, first, second) == checkpoint(db)
    assert db.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 2
    with pytest.raises(ValueError, match="differs"):
        send(db, synthetic_row(2, b"other"))
    with pytest.raises(ValueError, match="Noncontiguous"):
        send(db, synthetic_row(3), synthetic_row(5))
    assert checkpoint(db) == (2, second["checksum"])
    assert send(db, synthetic_row(3))[0] == 3
    db.close()


def test_synthetic_replication_rejects_modified_payload() -> None:
    db = sqlite3.connect(":memory:")
    initialize(db)
    original = synthetic_row(1)
    original["payload"] = base64.b64encode(b"modified").decode()
    with pytest.raises(ValueError, match="checksum"):
        send(db, original)
    assert checkpoint(db) == (0, None)


def test_isolated_restore_survives_partial_transfer_and_does_not_report_old_as_live(tmp_path):
    from infra.raw_replication import public_status

    db = sqlite3.connect(tmp_path / "source.db")
    initialize(db)
    first, old = synthetic_row(1), synthetic_row(2)
    manifest = json.loads(old["manifest"])
    manifest["source"]["lane"] = "backfill"
    manifest["received_at_utc"] = "2026-03-16T12:15:00+00:00"
    old["manifest"] = json.dumps(manifest)
    old["checksum"] = digest(old["manifest"].encode() + b"\0" + base64.b64decode(old["payload"]))
    send(db, first)
    snapshot = sqlite3.connect(tmp_path / "snapshot.db")
    db.backup(snapshot)
    with pytest.raises(ValueError):
        send(db, old, synthetic_row(4))
    db.close()
    restored = sqlite3.connect(tmp_path / "restored.db")
    snapshot.backup(restored)
    snapshot.close()
    assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert checkpoint(restored) == (1, first["checksum"])
    assert send(restored, first, old) == (2, old["checksum"])
    assert send(restored, old) == checkpoint(restored)
    status = public_status(restored, 1000)
    assert status["last_tick_batch_receipt_utc"] == NOW
    assert status["observed_rows_with_overlap"] == 4
    with pytest.raises(sqlite3.IntegrityError):
        restored.execute("DELETE FROM batches")
    restored.close()


def test_synthetic_parallel_lanes_and_legacy_strict_reader(tmp_path):
    from datetime import datetime

    from infra.audit_raw_windows import audit
    from infra.raw_replication import MT5_DTYPE, MT5_TICK, write_status
    from services.api.capture_status import read_capture_status

    db = sqlite3.connect(tmp_path / "replica.db")
    initialize(db)
    stamp = int(datetime.fromisoformat(NOW).timestamp())

    def frame(seq, lane, label):
        raw = MT5_TICK.pack(label, 10, 11, 0, 0, label * 1000, 3, 0)
        data = synthetic_row(seq, raw * 2)
        doc = json.loads(data["manifest"])
        doc["source"].update(lane=lane, quote_label_ms=stamp * 1000, capture_started_utc=NOW)
        doc.update(
            dtype=MT5_DTYPE,
            quality_status="CAPTURED",
            from_server_label_s=label,
            through_server_label_s=label,
            cursor=None if lane == "recent" else label,
        )
        data["manifest"] = json.dumps(doc)
        data["checksum"] = digest(data["manifest"].encode() + b"\0" + raw * 2)
        return data

    send(
        db, frame(1, "recent", stamp), frame(2, "recent", stamp), frame(3, "backfill", stamp - 500)
    )
    path = tmp_path / "status.json"
    write_status(path, db, 5 * 1024**3, [-5, 8])
    legacy = json.loads(path.read_text())
    assert not {"windows_minus_core_ms", "observation_lane", "capture_started_utc"}.intersection(
        legacy
    )
    assert legacy["last_tick_server_msc"] == stamp * 1000
    now = datetime.fromisoformat(NOW)
    result = read_capture_status(path, now)
    assert result.observation.observation_lane == "recent"
    assert result.observation.windows_minus_core_ms == (-5, 8)
    legacy["replicated_batches"] += 1
    path.write_text(json.dumps(legacy))
    assert read_capture_status(path, now).observation.observation_lane is None
    data = audit(db)
    assert data["rows_in_window"] == 6 and data["overlapping_copies_estimate"] == 2
    assert data["within_batch_repeats_retained"] == 3
    assert data["contiguous_cursor"] == stamp - 500
    assert data["canonical"] is False
    db.close()


@pytest.mark.parametrize("inside", [True, False])
def test_tick_projection_excludes_mt5_boundary_rows_without_changing_raw(inside, tmp_path):
    from datetime import datetime

    from infra.raw_replication import MT5_DTYPE, MT5_TICK, write_status
    from services.api.capture_status import read_capture_status

    now = datetime.fromisoformat(NOW)
    stop = int(now.timestamp()) - 1
    labels = [stop * 1000 + 999 if inside else (stop - 60) * 1000, (stop + 1) * 1000]
    raw = b"".join(MT5_TICK.pack(t // 1000, 10, 11, 0, 0, t, 3, 0) for t in labels)
    row = synthetic_row(1, raw)
    meta = json.loads(row["manifest"])
    meta["source"]["lane"] = "recent"
    meta.update(
        dtype=MT5_DTYPE,
        quality_status="CAPTURED",
        from_server_label_s=stop - 59,
        through_server_label_s=stop,
    )
    row["manifest"] = json.dumps(meta)
    row["checksum"] = digest(row["manifest"].encode() + b"\0" + raw)
    db = sqlite3.connect(":memory:")
    initialize(db)
    send(db, row)
    path = tmp_path / "status.json"
    write_status(path, db, 5 * 1024**3)
    result = read_capture_status(path, now)
    assert result.observation.last_tick_server_msc == (labels[0] if inside else None)
    assert result.tick_flow == ("RECENT_BATCH" if inside else "UNKNOWN")
    if not inside:
        assert result.status == "degraded" and "tick_label_missing" in result.reasons
    assert result.observation.observed_rows_with_overlap == 2
    assert db.execute("SELECT payload,sha256 FROM batches").fetchone() == (raw, row["checksum"])
    db.close()


def test_private_quote_ignores_backfill_boundaries_and_stale_heartbeat(tmp_path):
    from datetime import datetime, timedelta

    from infra.raw_replication import MT5_DTYPE, MT5_TICK, write_status
    from infra.replica_quote import publish, snapshot
    from services.api.capture_status import read_capture_status

    now = datetime.fromisoformat(NOW)
    stamp = int(now.timestamp()) - 2
    path = tmp_path / "status.json"
    store = tmp_path / "quotes.db"
    db = sqlite3.connect(store)
    initialize(db)

    def packet(i, lane):
        data = [(stamp - 300, 10), (stamp, 12), (stamp, 11), (stamp + 1, 19)]
        raw = b"".join(MT5_TICK.pack(t, b, b + 0.25, 0, 0, t * 1000, 3, 0) for t, b in data)
        row = synthetic_row(i, raw)
        meta = json.loads(row["manifest"])
        meta["source"].update(lane=lane, quote_label_ms=stamp * 1000, capture_started_utc=NOW)
        meta.update(
            dtype=MT5_DTYPE,
            quality_status="CAPTURED",
            rows=len(data),
            from_server_label_s=stamp - 300,
            through_server_label_s=stamp,
        )
        row["manifest"] = json.dumps(meta)
        row["checksum"] = digest(row["manifest"].encode() + b"\0" + raw)
        return row

    send(db, packet(1, "recent"), packet(2, "backfill"))
    write_status(path, db, 5 * 1024**3)
    target = tmp_path / "status.quote.json"
    publish(store, target)
    result = read_capture_status(path, now)
    assert result.recent_quote and result.quote.lane == "recent"
    assert result.quote.bid_ticks == 1100 and result.quote.ask_ticks == 1125
    assert len(result.quote.bars) == 2 and result.quote.bars[-1][1:] == (1200, 1200, 1100, 1100)
    stale = read_capture_status(path, now + timedelta(minutes=5))
    assert stale.quote == result.quote and not stale.recent_quote
    original = json.loads(target.read_text())
    target.write_text(json.dumps({**original, "extra": "unexpected"}))
    assert read_capture_status(path, now).quote is None
    target.write_text(json.dumps({**original, "ask_ticks": 500}))
    assert read_capture_status(path, now).quote is None
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE batches SET sha256='invalid' WHERE id=1")
    damaged = sqlite3.connect(":memory:")
    damaged.execute("CREATE TABLE batches(id,manifest,payload,sha256)")
    damaged.execute(
        "INSERT INTO batches VALUES(?,?,?,'invalid')",
        db.execute("SELECT id,manifest,payload FROM batches WHERE id=1").fetchone(),
    )
    with pytest.raises(ValueError):
        snapshot(damaged)
    damaged.close()
    db.close()

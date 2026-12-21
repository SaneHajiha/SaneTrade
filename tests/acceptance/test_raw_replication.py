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

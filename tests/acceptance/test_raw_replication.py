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

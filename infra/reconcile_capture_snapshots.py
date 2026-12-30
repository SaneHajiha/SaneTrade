"""Compare immutable private Core snapshots before and after a connectivity outage."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from infra.capture_continuity import inspect_snapshot
from infra.raw_replication import require_utc


def _read_only(snapshot: Path) -> sqlite3.Connection:
    db = sqlite3.connect(snapshot.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def reconcile(before: Path, after: Path, checked_at: str) -> dict[str, object]:
    """Keep acquisition receipts separate from market coverage and gate acceptance."""
    if before.resolve() == after.resolve():
        raise ValueError("Two distinct snapshot files are required")
    instant = require_utc(checked_at)
    baseline = inspect_snapshot(before, instant)
    recovered = inspect_snapshot(after, instant)
    with closing(_read_only(before)) as old, closing(_read_only(after)) as new:
        anchor = old.execute("SELECT max(id) FROM batches").fetchone()[0]
        if anchor is None:
            raise ValueError("Pre-outage snapshot provides no checkpoint")
        previous = old.execute("SELECT id, sha256 FROM batches ORDER BY id")
        retained = new.execute("SELECT id, sha256 FROM batches WHERE id<=? ORDER BY id", (anchor,))
        unchanged = all(a == b for a, b in zip(previous, retained, strict=False))
        retained_rows = new.execute(
            "SELECT count(*) FROM batches WHERE id<=?", (anchor,)
        ).fetchone()[0]
        prefix_ok = unchanged and baseline["verified_envelopes"] == retained_rows
        appended = new.execute("SELECT count(*) FROM batches WHERE id>?", (anchor,)).fetchone()[0]
    return {
        "baseline_snapshot_last_id": anchor,
        "baseline_prefix_unchanged": prefix_ok,
        "appended_envelopes": appended,
        "post_snapshot_last_receipt": recovered["last_receipt"],
        "missing_envelope_ranges": recovered["missing_ids"],
        "receipt_anomalies": recovered["receipt_anomalies"],
        "post_snapshot_quality_counts": recovered["counts"],
        "uncertain_windows": len(recovered["uncertain"]),
        "revisit_counts": recovered["revisits"],
        "verified_envelope_hash": recovered["descending_chain_sha256"],
        "missing_market_tick_count": None,
        "market_continuity_verified": False,
        "acceptance": None,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("before", type=Path)
    cli.add_argument("after", type=Path)
    cli.add_argument("--checked-at", required=True)
    args = cli.parse_args()
    result = reconcile(args.before, args.after, args.checked_at)
    print(json.dumps(result))
    if not result["baseline_prefix_unchanged"]:
        raise SystemExit(1)

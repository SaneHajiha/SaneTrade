"""Online backup and aggregate health warning without reading source rows to stdout."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from shutil import disk_usage
from time import monotonic


def backup(source: Path, destination: Path) -> dict[str, object]:
    if disk_usage(destination.parent).free < source.stat().st_size * 3 + 2 * 1024**3:
        raise OSError("Backup disk reserve")
    started = monotonic()

    def progress(status: int, remaining: int, total: int) -> None:
        if monotonic() - started > 60:
            raise TimeoutError("Online backup time limit")

    pending = destination.with_suffix(".partial")
    with pending.open("xb"):
        pass
    try:
        with (
            closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as live,
            closing(sqlite3.connect(pending)) as result,
        ):
            live.backup(result, pages=128, progress=progress)
            result.execute("PRAGMA journal_mode=DELETE")
            if result.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Replica backup integrity check failed")
            count = result.execute("SELECT COUNT(*) FROM batches").fetchone()[0]
        with pending.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        os.link(pending, destination)
        return {"batches": count, "sha256": checksum}
    finally:
        pending.unlink(missing_ok=True)


def monitor(status_path: Path, previous_path: Path) -> None:
    now = datetime.now(UTC)
    state = "OK"
    try:
        raw = json.loads(status_path.read_text(encoding="utf-8"))
        transfer = datetime.fromisoformat(raw["transfer_utc"])
        capture = datetime.fromisoformat(raw["capture_utc"])
        if now - transfer > timedelta(seconds=180) or now - capture > timedelta(seconds=90):
            state = "STALE"
        elif raw["capture_state"] != "CONNECTED":
            state = "CAPTURE_DISCONNECTED"
        elif min(raw["core_free_bytes"], raw["windows_free_bytes"]) < 3 * 1024**3:
            state = "DISK_HEADROOM_LOW"
    except (OSError, ValueError, TypeError, KeyError):
        state = "UNKNOWN"
    previous = previous_path.read_text(encoding="utf-8") if previous_path.exists() else None
    if state != previous:
        print(
            f"Capture and replication health: {state}",
            file=sys.stderr if state != "OK" else sys.stdout,
        )
        previous_path.write_text(state, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("backup", "monitor"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.mode == "backup":
        name = f"replica-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.sqlite3"
        try:
            print(json.dumps(backup(args.source, args.destination / name)))
        except (OSError, sqlite3.Error, ValueError) as error:
            print(f"Raw backup failed ({type(error).__name__})", file=sys.stderr)
            raise SystemExit(4) from None
    else:
        monitor(args.source, args.destination)


if __name__ == "__main__":
    main()

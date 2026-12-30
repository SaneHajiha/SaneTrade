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


def capture_incident(
    status_path: Path, now: datetime, *, disk_warning_bytes: int = 3 * 1024**3
) -> str:
    if type(disk_warning_bytes) is not int or disk_warning_bytes < 1:
        raise ValueError("Disk warning threshold must be a positive number of bytes")
    state = "OK"
    try:
        with status_path.open("rb") as stream:
            data = stream.read(8193)
        if len(data) > 8192:
            return "UNKNOWN"
        raw = json.loads(data)
        transfer = datetime.fromisoformat(raw["transfer_utc"])
        capture = datetime.fromisoformat(raw["capture_utc"])
        transfer_age, capture_age = now - transfer, now - capture
        if min(transfer_age, capture_age) < timedelta(seconds=-5):
            state = "CLOCK_SKEW"
        elif transfer_age > timedelta(seconds=180):
            state = "TRANSFER_STALE"
        elif capture_age > timedelta(seconds=90):
            state = "CAPTURE_STALE"
        elif raw["capture_state"] != "CONNECTED":
            state = "CAPTURE_DISCONNECTED"
        else:
            headroom = (raw["core_free_bytes"], raw["windows_free_bytes"])
            if not all(type(value) is int and value >= 0 for value in headroom):
                return "UNKNOWN"
            if min(headroom) < disk_warning_bytes:
                state = "DISK_HEADROOM_LOW"
    except (OSError, ValueError, TypeError, KeyError):
        state = "UNKNOWN"
    return state


def monitor(
    status_path: Path,
    previous_path: Path,
    *,
    now: datetime | None = None,
    disk_warning_bytes: int = 3 * 1024**3,
) -> None:
    state = capture_incident(
        status_path, now or datetime.now(UTC), disk_warning_bytes=disk_warning_bytes
    )
    previous = previous_path.read_text(encoding="utf-8") if previous_path.exists() else None
    if state != previous:
        print(
            f"Capture and replication health: {state}",
            file=sys.stderr if state != "OK" else sys.stdout,
        )
        pending = previous_path.with_suffix(".pending")
        pending.write_text(state, encoding="utf-8")
        pending.replace(previous_path)


def plan_retention(directory: Path, *, days: int, minimum: int, now: datetime) -> dict[str, int]:
    """Dry run for encrypted-backup policy review. Keep the newest copies."""
    if days < 1 or minimum < 2 or now.tzinfo is None:
        raise ValueError("Provide a retention window and at least two retained backups")
    cutoff = now.astimezone(UTC) - timedelta(days=days)
    points = []
    for path in directory.glob("replica-*.sqlite3"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            stamp = datetime.strptime(path.name, "replica-%Y%m%dT%H%M%SZ.sqlite3").replace(
                tzinfo=UTC
            )
        except ValueError:
            continue
        points.append((stamp, path))
    points.sort(reverse=True)
    expired = [path for stamp, path in points[minimum:] if stamp < cutoff]
    return {
        "backups": len(points),
        "retention_days": days,
        "kept_at_least": minimum,
        "eligible_count": len(expired),
        "eligible_bytes": sum(path.stat().st_size for path in expired),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("backup", "monitor", "plan-retention"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, nargs="?")
    parser.add_argument("--days", type=int)
    parser.add_argument("--minimum", type=int)
    parser.add_argument("--disk-warning-bytes", type=int)
    args = parser.parse_args()
    if args.disk_warning_bytes is not None and (
        args.mode != "monitor" or args.disk_warning_bytes < 1
    ):
        parser.error("--disk-warning-bytes requires monitor mode and a positive threshold")
    if args.mode == "plan-retention":
        if args.days is None or args.minimum is None or args.destination is not None:
            parser.error("plan-retention requires a directory, --days and --minimum")
        print(
            json.dumps(
                plan_retention(
                    args.source, days=args.days, minimum=args.minimum, now=datetime.now(UTC)
                )
            )
        )
        return
    if args.destination is None:
        parser.error("Destination is required")
    if args.mode == "backup":
        name = f"replica-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.sqlite3"
        try:
            print(json.dumps(backup(args.source, args.destination / name)))
        except (OSError, sqlite3.Error, ValueError) as error:
            print(f"Raw backup failed ({type(error).__name__})", file=sys.stderr)
            raise SystemExit(4) from None
    else:
        monitor(
            args.source, args.destination, disk_warning_bytes=args.disk_warning_bytes or 3 * 1024**3
        )


if __name__ == "__main__":
    main()

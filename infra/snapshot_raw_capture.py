"""Make a consistent private backup of a running SQLite capture spool."""

import argparse
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import disk_usage


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("spool", type=Path)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    source, target = args.spool.resolve(), args.snapshot.resolve()
    if source.parent != target.parent or source == target:
        raise ValueError("Snapshot must remain in the private spool directory")
    if disk_usage(target.parent).free < source.stat().st_size * 3 + 2 * 1024**3:
        raise OSError("Insufficient reserve for a snapshot")
    with target.open("xb"):
        pass
    try:
        with (
            closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as live,
            closing(sqlite3.connect(target)) as backup,
        ):
            live.backup(backup)
            backup.execute("PRAGMA journal_mode=DELETE")
            if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Snapshot failed SQLite integrity check")
        with target.open("rb") as stream:
            print(hashlib.file_digest(stream, "sha256").hexdigest())
    except Exception:
        target.unlink()
        raise


if __name__ == "__main__":
    main()

"""Private append-only acquisition of terminal tick batches and gap observations."""

import errno
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from shutil import disk_usage
from typing import Literal

Status = Literal["CAPTURED", "EMPTY_UNVERIFIED", "SOURCE_ERROR", "CLOCK_REGRESSION"]


@dataclass(frozen=True)
class Window:
    start: int
    stop: int


def next_window(cursor: int | None, latest: int, overlap: int, limit: int) -> Window:
    """Bounds are integral seconds on the unmodified terminal clock, inclusive."""
    end = latest - 1
    start = end - overlap if cursor is None or end < cursor else cursor - overlap + 1
    return Window(start, min(end, start + limit - 1))


class Spool:
    def __init__(self, path: Path, reserve_bytes: int):
        if reserve_bytes < 0:
            raise ValueError("Invalid disk reserve")
        self.path = path
        self.reserve_bytes = reserve_bytes
        self.check_space()
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY,
                manifest TEXT NOT NULL,
                payload BLOB NOT NULL,
                sha256 TEXT NOT NULL,
                cursor INTEGER
            );
            CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON observations
                BEGIN SELECT RAISE(ABORT, 'append-only'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON observations
                BEGIN SELECT RAISE(ABORT, 'append-only'); END;
            CREATE TABLE IF NOT EXISTS collector_health (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                state TEXT NOT NULL,
                received_utc TEXT NOT NULL,
                terminal_build INTEGER
            );
            """
        )

    def check_space(self, payload_bytes: int = 0) -> None:
        if disk_usage(self.path.parent).free < self.reserve_bytes + 3 * payload_bytes:
            raise OSError(errno.ENOSPC, "Raw spool storage reserve breached")

    def cursor(self) -> int | None:
        row = self.conn.execute(
            "SELECT cursor FROM observations WHERE cursor IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return int(row[0]) if row else None

    def append(
        self,
        *,
        source: dict[str, object],
        received_utc: str,
        status: Status,
        window: Window | None = None,
        payload: bytes = b"",
        row_count: int = 0,
        dtype: str | None = None,
        flags: dict[str, int] | None = None,
        cursor: int | None = None,
    ) -> None:
        self.check_space(len(payload))
        manifest = json.dumps(
            {
                "version": 1,
                "source": source,
                "received_at_utc": received_utc,
                "quality_status": status,
                "source_time_status": "UNVERIFIED_DST",
                "event_time_utc": None,
                "from_server_label_s": window.start if window else None,
                "through_server_label_s": window.stop if window else None,
                "encoding": "numpy-c-bytes" if dtype else None,
                "dtype": dtype,
                "rows": row_count,
                "flags": flags or {},
                "payload_sha256": hashlib.sha256(payload).hexdigest(),
                "cursor": cursor,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        checksum = hashlib.sha256(manifest.encode("utf-8") + b"\0" + payload).hexdigest()
        with self.conn:
            self.conn.execute(
                "INSERT INTO observations(manifest,payload,sha256,cursor) VALUES (?,?,?,?)",
                (manifest, payload, checksum, cursor),
            )

    def close(self) -> None:
        self.conn.close()

    def heartbeat(self, state: str, received_utc: str, build: int | None) -> None:
        self.check_space()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO collector_health VALUES(1,?,?,?)
                ON CONFLICT(id) DO UPDATE SET state=excluded.state,
                    received_utc=excluded.received_utc, terminal_build=excluded.terminal_build
                """,
                (state, received_utc, build),
            )
        self.path.with_suffix(".heartbeat").touch()

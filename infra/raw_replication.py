"""Incremental, mutually authenticated replication of private capture envelopes."""

import argparse
import base64
import hashlib
import hmac
import json
import socket
import sqlite3
import ssl
import struct
import sys
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address
from pathlib import Path
from shutil import disk_usage
from typing import Any
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

LIMIT = 48
MAX_BODY = 8 * 1024**2
SOURCE = {"broker": "xChief", "mode": "demo", "symbol": "XAUUSD.p"}


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def require_utc(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Invalid timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() != UTC.utcoffset(None):
        raise ValueError("Expected UTC timestamp")
    return parsed


def envelope(item: dict[str, Any]) -> tuple[int, str, bytes, str]:
    seq, manifest, checksum = item["seq"], item["manifest"], item["checksum"]
    if type(seq) is not int or seq <= 0 or len(manifest) > 8192:
        raise ValueError("Invalid envelope identity")
    payload = base64.b64decode(item["payload"], validate=True)
    record = json.loads(manifest)
    if (
        record["version"] != 1
        or record["source_time_status"] != "UNVERIFIED_DST"
        or record["event_time_utc"] is not None
        or not all(record["source"].get(key) == value for key, value in SOURCE.items())
        or type(record["rows"]) is not int
        or record["rows"] < 0
    ):
        raise ValueError("Unexpected capture provenance")
    require_utc(record["received_at_utc"])
    if not (
        hmac.compare_digest(record["payload_sha256"], digest(payload))
        and hmac.compare_digest(checksum, digest(manifest.encode() + b"\0" + payload))
    ):
        raise ValueError("Invalid capture checksum")
    return seq, manifest, payload, checksum


def checkpoint(db: sqlite3.Connection) -> tuple[int, str | None]:
    row = db.execute("SELECT id, sha256 FROM batches ORDER BY id DESC LIMIT 1").fetchone()
    return (row[0], row[1]) if row else (0, None)


def initialize(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY, manifest TEXT NOT NULL, payload BLOB NOT NULL,
            sha256 TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS no_update BEFORE UPDATE ON batches
          BEGIN SELECT RAISE(ABORT, 'append-only'); END;
        CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON batches
          BEGIN SELECT RAISE(ABORT, 'append-only'); END;
        CREATE TABLE IF NOT EXISTS replication_status (
            id INTEGER PRIMARY KEY CHECK(id=1), transfer_utc TEXT NOT NULL, capture_utc TEXT,
            capture_state TEXT NOT NULL, free_bytes INTEGER NOT NULL
        );
    """)


MT5_DTYPE = repr(
    [
        ("time", "<i8"),
        ("bid", "<f8"),
        ("ask", "<f8"),
        ("last", "<f8"),
        ("volume", "<u8"),
        ("time_msc", "<i8"),
        ("flags", "<u4"),
        ("volume_real", "<f8"),
    ]
)
MT5_TICK = struct.Struct("<qdddQqId")


def public_status(db: sqlite3.Connection, free_bytes: int) -> dict[str, Any]:
    state = db.execute(
        "SELECT transfer_utc,capture_utc,capture_state,free_bytes FROM replication_status"
    ).fetchone()
    batches, ticks, unavailable = db.execute("""
        SELECT COUNT(*), COALESCE(SUM(json_extract(manifest,'$.rows')),0),
           COALESCE(SUM(json_extract(manifest,'$.quality_status') != 'CAPTURED'),0)
        FROM batches
    """).fetchone()
    quote = db.execute("""
        SELECT manifest,payload FROM batches WHERE json_extract(manifest,'$.rows') > 0
        AND COALESCE(json_extract(manifest,'$.source.lane'),'legacy') <> 'backfill'
        AND COALESCE(json_extract(manifest,'$.quality_status'),'CAPTURED') = 'CAPTURED'
        ORDER BY id DESC LIMIT 1
    """).fetchone()
    tick_label = quote_receipt = None
    if quote:
        manifest, payload = quote
        metadata = json.loads(manifest)
        quote_receipt = metadata["received_at_utc"]
        if metadata.get("dtype") == MT5_DTYPE and len(payload) == metadata["rows"] * MT5_TICK.size:
            # MT5 is queried through stop + 1 to retain the last milliseconds.
            # Keep all raw rows, but never let that extra boundary attest freshness.
            start = metadata.get("from_server_label_s")
            stop = metadata.get("through_server_label_s")
            if type(start) is int and type(stop) is int and start <= stop:
                for pos in range(len(payload) - MT5_TICK.size, -1, -MT5_TICK.size):
                    label = MT5_TICK.unpack_from(payload, pos)[5]
                    if start <= label // 1000 <= stop:
                        tick_label = label
                        break
    return {
        "replicated_batches": batches,
        "observed_rows_with_overlap": ticks,
        "unverified_windows": unavailable,
        "last_tick_server_msc": tick_label,
        "last_tick_batch_receipt_utc": quote_receipt,
        "dst": "UNVERIFIED_DST",
        "transfer_utc": state[0] if state else None,
        "capture_utc": state[1] if state else None,
        "capture_state": state[2] if state else "UNKNOWN",
        "windows_free_bytes": state[3] if state else None,
        "core_free_bytes": free_bytes,
    }


def offset_bounds(sent: datetime, received: datetime, server: object) -> tuple[int, int] | None:
    """Windows minus Core, bounded by one authenticated checkpoint round trip."""
    if not isinstance(server, str) or not 0 <= (received - sent).total_seconds() <= 10:
        return None
    remote = require_utc(server)
    from math import ceil, floor

    return (
        floor((sent - remote).total_seconds() * 1000),
        ceil((received - remote).total_seconds() * 1000),
    )


def write_status(
    path: Path | None, db: sqlite3.Connection, free_bytes: int, clock: object = None
) -> None:
    if path:
        status = public_status(db, free_bytes)
        # Keep the original file byte-schema compatible with strict readers.
        # A separate generation-bound extension is optional on either side.
        fields = {}
        if (
            isinstance(clock, list)
            and len(clock) == 2
            and all(type(v) is int and abs(v) <= 86400000 for v in clock)
            and 0 <= clock[1] - clock[0] <= 10002
        ):
            fields["windows_minus_core_ms"] = clock
        recent = db.execute("""
            SELECT manifest FROM batches WHERE json_extract(manifest,'$.rows') > 0
            AND json_extract(manifest,'$.quality_status') = 'CAPTURED'
            AND COALESCE(json_extract(manifest,'$.source.lane'),'legacy') <> 'backfill'
            ORDER BY id DESC LIMIT 1
        """).fetchone()
        if recent:
            meta = json.loads(recent[0])
            src = meta["source"]
            if meta["received_at_utc"] == status["last_tick_batch_receipt_utc"] and src.get(
                "lane"
            ) in ("recent", "contiguous"):
                fields["observation_lane"] = src["lane"]
                if isinstance(src.get("capture_started_utc"), str):
                    fields["capture_started_utc"] = src["capture_started_utc"]
                if type(src.get("quote_label_ms")) is int:
                    fields["terminal_quote_label_ms"] = src["quote_label_ms"]
        for target, document in (
            (path.with_suffix(".detail.json"), {**status, **fields}),
            (path, status),
        ):
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(document), encoding="utf-8")
            temporary.chmod(0o644)
            temporary.replace(target)


def ingest(
    db: sqlite3.Connection, body: dict[str, Any], *, transfer_at: str
) -> tuple[int, str | None]:
    records = body["batches"]
    if not isinstance(records, list) or len(records) > LIMIT:
        raise ValueError("Unexpected batch count")
    rows = [envelope(item) for item in records]
    health = body["health"]
    if health["state"] not in ("CONNECTED", "DISCONNECTED", "PERMISSION_BLOCKED", "UNKNOWN"):
        raise ValueError("Unexpected capture state")
    if health["utc"] is not None:
        require_utc(health["utc"])
    if type(health["free_bytes"]) is not int or health["free_bytes"] < 0:
        raise ValueError("Invalid source capacity")
    with db:
        db.execute("BEGIN IMMEDIATE")
        tail, _ = checkpoint(db)
        for seq, manifest, blob, checksum in rows:
            if seq <= tail:
                previous = db.execute("SELECT sha256 FROM batches WHERE id=?", (seq,)).fetchone()
                if previous is None or not hmac.compare_digest(previous[0], checksum):
                    raise ValueError("Previously accepted batch differs")
            elif seq == tail + 1:
                db.execute("INSERT INTO batches VALUES(?,?,?,?)", (seq, manifest, blob, checksum))
                tail = seq
            else:
                raise ValueError("Noncontiguous replication sequence")
        db.execute(
            """INSERT INTO replication_status VALUES(1,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET transfer_utc=excluded.transfer_utc,
                 capture_utc=excluded.capture_utc, capture_state=excluded.capture_state,
                 free_bytes=excluded.free_bytes""",
            (transfer_at, health["utc"], health["state"], health["free_bytes"]),
        )
        return checkpoint(db)


class Receiver(HTTPServer):
    def __init__(self, args: argparse.Namespace):
        self.store = args.store
        self.reserve = args.reserve_bytes
        self.peer = args.peer
        self.fingerprint = args.client_sha256.lower()
        self.status_file = args.status_file
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(args.cert, args.key)
        self.tls.load_verify_locations(cafile=args.ca)
        self.tls.verify_mode = ssl.CERT_REQUIRED
        with closing(sqlite3.connect(self.store)) as db:
            initialize(db)
        super().__init__((args.bind, args.port), Handler)

    def restore_status(self) -> None:
        if self.status_file is None:
            return
        # Keep the original capture and transfer timestamps after a reboot.
        # An unavailable status directory must not prevent reception.
        try:
            with closing(sqlite3.connect(self.store)) as db:
                db.execute("PRAGMA query_only=ON")
                write_status(self.status_file, db, disk_usage(self.store.parent).free)
        except (OSError, sqlite3.Error, ValueError) as error:
            print(f"Replication status unavailable ({type(error).__name__})", file=sys.stderr)

    def get_request(self) -> tuple[socket.socket, Any]:
        conn, peer = super().get_request()
        conn.settimeout(8)
        active = conn
        try:
            if peer[0] != self.peer:
                raise OSError("Unapproved network peer")
            secure = self.tls.wrap_socket(conn, server_side=True)
            active = secure
            if not hmac.compare_digest(
                digest(secure.getpeercert(binary_form=True)), self.fingerprint
            ):
                raise OSError("Unapproved client certificate")
            return secure, peer
        except OSError:
            active.close()
            raise


class Handler(BaseHTTPRequestHandler):
    server: Receiver

    def log_message(self, format: str, *args: Any) -> None:
        return

    def reply(self, status: int, data: dict[str, Any]) -> None:
        payload = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        if self.path != "/v1/checkpoint":
            self.reply(404, {"error": "path"})
            return
        with closing(sqlite3.connect(self.server.store)) as db:
            tail, checksum = checkpoint(db)
        self.reply(
            200, {"cursor": tail, "checksum": checksum, "server_utc": datetime.now(UTC).isoformat()}
        )

    def do_POST(self) -> None:
        if self.path != "/v1/batches":
            self.reply(404, {"error": "path"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                self.reply(413, {"error": "size"})
                return
            if disk_usage(self.server.store.parent).free < self.server.reserve + length * 4:
                self.reply(507, {"error": "reserve"})
                return
            body = json.loads(self.rfile.read(length))
            with closing(sqlite3.connect(self.server.store)) as db:
                tail, checksum = ingest(db, body, transfer_at=datetime.now(UTC).isoformat())
                write_status(
                    self.server.status_file,
                    db,
                    disk_usage(self.server.store.parent).free,
                    body.get("offset_bounds"),
                )
        except (ValueError, KeyError, TypeError, AttributeError):
            self.reply(409, {"error": "invalid_batch"})
        except (OSError, sqlite3.Error):
            self.reply(503, {"error": "storage_unavailable"})
        else:
            self.reply(200, {"cursor": tail, "checksum": checksum})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


def upload(args: argparse.Namespace) -> None:
    context = ssl.create_default_context(cafile=args.ca)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(args.cert, args.key)
    from urllib.request import ProxyHandler

    client = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=context))
    endpoint = f"https://{args.peer}:{args.port}/v1"
    sent = datetime.now(UTC)
    with client.open(endpoint + "/checkpoint", timeout=10) as response:
        remote = json.load(response)
    bounds = offset_bounds(sent, datetime.now(UTC), remote.get("server_utc"))
    cursor = remote["cursor"]
    with closing(sqlite3.connect(f"{args.store.as_uri()}?mode=ro", uri=True, timeout=3)) as db:
        if cursor:
            prefix = db.execute("SELECT sha256 FROM observations WHERE id=?", (cursor,)).fetchone()
            if prefix is None or not hmac.compare_digest(prefix[0], remote["checksum"]):
                raise ValueError("Core checkpoint differs from local capture")
        for _ in range(12):
            health = db.execute(
                "SELECT state, received_utc FROM collector_health WHERE id=1"
            ).fetchone()
            rows = db.execute(
                """SELECT id, manifest, payload, sha256 FROM observations
                   WHERE id>? ORDER BY id LIMIT ?""",
                (cursor, LIMIT),
            ).fetchall()
            data = {
                "batches": [],
                "offset_bounds": bounds,
                "health": {
                    "state": health[0] if health else "UNKNOWN",
                    "utc": health[1] if health else None,
                    "free_bytes": disk_usage(args.store.parent).free,
                },
            }
            used = 512
            end_hash = remote["checksum"]
            for seq, manifest, blob, checksum in rows:
                encoded = base64.b64encode(blob).decode()
                used += len(encoded) + 2 * len(manifest) + 256
                if used > MAX_BODY:
                    if not data["batches"]:
                        raise ValueError("A capture envelope exceeds the transport limit")
                    break
                data["batches"].append(
                    {"seq": seq, "manifest": manifest, "payload": encoded, "checksum": checksum}
                )
                end_hash = checksum
            request = Request(  # noqa: S310 — fixed HTTPS scheme and parsed IPv4 peer
                endpoint + "/batches",
                data=json.dumps(data).encode(),
                headers={"Content-Type": "application/json"},
            )
            with client.open(request, timeout=15) as response:
                remote = json.load(response)
            expected = data["batches"][-1]["seq"] if data["batches"] else cursor
            if remote != {"cursor": expected, "checksum": end_hash}:
                raise ValueError("Core acknowledgement mismatch")
            cursor = expected
            if len(data["batches"]) == len(rows) and len(rows) < LIMIT:
                break
    print(f"Core checkpoint {cursor}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("serve", "upload"))
    parser.add_argument("--store", type=lambda arg: Path(arg).resolve(), required=True)
    parser.add_argument("--bind")
    parser.add_argument("--peer", required=True)
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--client-sha256")
    parser.add_argument("--status-file", type=Path)
    parser.add_argument("--reserve-bytes", type=int, default=2 * 1024**3)
    args = parser.parse_args()
    args.peer = str(IPv4Address(args.peer))
    if args.mode == "serve":
        if not args.bind or not args.client_sha256 or args.reserve_bytes < 0:
            parser.error("Serve requires a bind address, client fingerprint and disk reserve")
        with Receiver(args) as service:
            service.restore_status()
            service.serve_forever()
    else:
        try:
            upload(args)
        except (OSError, ValueError, sqlite3.Error) as error:
            print(f"Replication unavailable ({type(error).__name__})", file=sys.stderr)
            raise SystemExit(4) from None


if __name__ == "__main__":
    main()

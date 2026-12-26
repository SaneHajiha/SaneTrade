"""Verify the live private spool and emit aggregate evidence only."""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("spool", type=Path)
    args = parser.parse_args()
    spool = args.spool.resolve()
    with sqlite3.connect(f"{spool.as_uri()}?mode=ro", uri=True) as conn:
        counts = conn.execute(
            """SELECT json_extract(manifest,'$.quality_status'), COUNT(*),
                      SUM(json_extract(manifest,'$.rows'))
               FROM observations GROUP BY 1 ORDER BY 1"""
        ).fetchall()
        verified = 0
        for manifest, payload, checksum in conn.execute(
            "SELECT manifest, payload, sha256 FROM observations ORDER BY id DESC LIMIT 100"
        ):
            record = json.loads(manifest)
            if hashlib.sha256(payload).hexdigest() != record["payload_sha256"]:
                raise ValueError("Raw checksum mismatch")
            if hashlib.sha256(manifest.encode("utf-8") + b"\0" + payload).hexdigest() != checksum:
                raise ValueError("Envelope checksum mismatch")
            if (
                record["source_time_status"] != "UNVERIFIED_DST"
                or record["event_time_utc"] is not None
            ):
                raise ValueError("Unverified DST anchor was populated")
            verified += 1
        received_range = conn.execute(
            """SELECT MIN(json_extract(manifest,'$.received_at_utc')),
                      MAX(json_extract(manifest,'$.received_at_utc'))
               FROM observations"""
        ).fetchone()
        row = conn.execute(
            "SELECT state, received_utc, terminal_build FROM collector_health"
        ).fetchone()
        heartbeat = (
            None
            if row is None
            else {
                "state": row[0],
                "utc": row[1],
                "terminal_build": row[2],
                "dst": "UNVERIFIED",
            }
        )
    print(
        json.dumps(
            {
                "batches_by_quality": counts,
                "checksum_verified": verified,
                "batch_receipt_range_utc": received_range,
                "heartbeat": heartbeat,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

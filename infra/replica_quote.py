"""Read-only, non-canonical MT5 Bid candles for the authenticated dashboard."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from infra.raw_replication import MT5_DTYPE, MT5_TICK, SOURCE, digest, require_utc

DAY = 86400000
FRAME = 300000


def ticks(value: float) -> int:
    scaled = Decimal(str(value)) * 100
    if not scaled.is_finite() or not 0 < scaled < 100000000 or scaled != scaled.to_integral_value():
        raise ValueError("Invalid XAUUSD.p price")
    return int(scaled)


def snapshot(db: sqlite3.Connection) -> dict[str, Any] | None:
    """Summarize observed prices only. No imputed prices, volume or UTC conversion."""
    high_water = db.execute("SELECT max(id) FROM batches").fetchone()[0]
    if not high_water:
        return None
    latest: dict[str, Any] | None = None
    bars: dict[int, list[int]] = {}
    # Page by sequence. Release the read transaction between pages.
    before = high_water + 1
    for _ in range(64):
        rows = db.execute(
            """SELECT id,manifest,payload,sha256 FROM batches WHERE id<?
               AND json_extract(manifest,'$.source.lane') IN ('recent','contiguous')
               AND json_extract(manifest,'$.quality_status')='CAPTURED'
               AND json_extract(manifest,'$.rows')>0 ORDER BY id DESC LIMIT 48""",
            (before,),
        ).fetchall()
        if not rows:
            break
        for seq, manifest, data, checksum in rows:
            before = seq
            meta = json.loads(manifest)
            source = meta["source"]
            if (
                len(manifest) > 8192
                or meta["version"] != 1
                or meta["source_time_status"] != "UNVERIFIED_DST"
                or meta["event_time_utc"] is not None
                or any(source.get(k) != v for k, v in SOURCE.items())
                or meta["dtype"] != MT5_DTYPE
                or len(data) != meta["rows"] * MT5_TICK.size
                or digest(data) != meta["payload_sha256"]
                or digest(manifest.encode() + b"\x00" + data) != checksum
            ):
                raise ValueError("Invalid capture envelope")
            receipt = require_utc(meta["received_at_utc"])
            if (
                latest
                and (datetime.fromisoformat(latest["receipt_utc"]) - receipt).total_seconds()
                > 90000
            ):
                break
            for pos in range(len(data) - MT5_TICK.size, -1, -MT5_TICK.size):
                seconds, bid, ask, _, _, stamp, _, _ = MT5_TICK.unpack_from(data, pos)
                if (
                    stamp // 1000 != seconds
                    or not meta["from_server_label_s"] <= seconds <= meta["through_server_label_s"]
                ):
                    continue
                b, a = ticks(bid), ticks(ask)
                if a < b:
                    raise ValueError("Crossed quote")
                if latest is None or stamp > latest["label_ms"]:
                    if latest and stamp // DAY != latest["label_ms"] // DAY:
                        bars.clear()
                    latest = dict(
                        label_ms=stamp,
                        receipt_utc=receipt.isoformat(),
                        bid_ticks=b,
                        ask_ticks=a,
                        lane=source["lane"],
                    )
                if stamp // DAY != latest["label_ms"] // DAY:
                    continue
                frame = stamp // FRAME * FRAME
                # Newest batches and rows first: keep the final same-ms observation as close.
                bar = bars.setdefault(frame, [stamp, stamp, b, b, b, b])
                if stamp <= bar[0]:
                    bar[0], bar[2] = stamp, b
                if stamp > bar[1]:
                    bar[1], bar[5] = stamp, b
                bar[3] = max(b, bar[3])
                bar[4] = min(b, bar[4])
        else:
            continue
        break
    if latest:
        latest["bars"] = [[k, *bars[k][2:]] for k in sorted(bars)]
    return latest


def publish(store: Path, target: Path) -> None:
    if target.resolve() == store.resolve() or target.name != "status.quote.json":
        raise ValueError("Unexpected projection path")
    with closing(
        sqlite3.connect(store.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as db:
        db.execute("PRAGMA query_only=ON")
        result = snapshot(db)
    if result:
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, separators=(",", ":")), encoding="ascii")
        temporary.chmod(0o644)
        temporary.replace(target)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("store", type=Path)
    cli.add_argument("target", type=Path)
    args = cli.parse_args()
    publish(args.store, args.target)

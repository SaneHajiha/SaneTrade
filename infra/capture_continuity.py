"""A54 evidence for a private, restored Core snapshot. No quotes, UTC inference or gate verdict."""

import argparse
import base64
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

from infra.raw_replication import MT5_DTYPE, MT5_TICK, envelope, require_utc

RECEIPT_LIMIT = 180
MAX_WINDOW = 120


def _receipt_context(meta: dict, received: datetime) -> dict:
    return {
        "received_at_utc": received.isoformat(),
        "lane": meta["source"].get("lane", "legacy"),
        "request_start_label": meta.get("from_server_label_s"),
        "request_end_label": meta.get("through_server_label_s"),
        "cursor_label": meta.get("cursor"),
        "quality": meta["quality_status"],
    }


def inspect_snapshot(path: Path, as_of: datetime) -> dict:
    """Walk backwards. Only later non-empty observations can revisit a failed request."""
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return _scan(db, require_utc(as_of.isoformat()))


def _scan(db: sqlite3.Connection, as_of: datetime) -> dict:
    observed = db.execute("SELECT id, manifest, payload, sha256 FROM batches ORDER BY id DESC")
    counts: Counter[str] = Counter()
    gaps = []
    uncertain = []
    # Only the newest collection id is necessary for each server-label second.
    newer: dict[int, int] = {}
    chain = hashlib.sha256()
    newest = previous = previous_id = newer_context = None
    ids = []
    for seq, encoded, payload, checksum in observed:
        envelope(
            dict(seq=seq, manifest=encoded, payload=base64.b64encode(payload), checksum=checksum)
        )
        chain.update(seq.to_bytes(8, "big") + bytes.fromhex(checksum))
        meta = json.loads(encoded)
        lane = meta["source"].get("lane", "legacy")
        if lane not in {"legacy", "backfill", "recent", "contiguous"}:
            raise ValueError("Invalid lane")
        if lane == "recent" and meta.get("cursor") is not None:
            raise ValueError("Recent request advanced recovery")
        stamp = require_utc(meta["received_at_utc"])
        context = _receipt_context(meta, stamp)
        if previous_id is not None and previous_id != seq + 1:
            ids.append([seq + 1, previous_id - 1])
        if newest is None:
            newest = stamp
        delta = ((previous or as_of) - stamp).total_seconds()
        if delta > RECEIPT_LIMIT or delta < 0:
            gaps.append(
                dict(
                    after=seq,
                    before=previous_id,
                    seconds=delta,
                    reason="REGRESSION"
                    if delta < 0
                    else ("STALE_AT_SNAPSHOT" if previous is None else "RECEIPT_GAP"),
                    before_context=context,
                    after_context=newer_context,
                    market_utc=None,
                    market_reason="UNVERIFIED_DST",
                )
            )
        previous_id, previous = seq, stamp
        newer_context = context
        start, stop = meta["from_server_label_s"], meta["through_server_label_s"]
        quality = meta["quality_status"]
        if quality not in {"CAPTURED", "CLOCK_REGRESSION", "EMPTY_UNVERIFIED", "SOURCE_ERROR"}:
            raise ValueError("Unknown observation quality")
        counts[quality] += 1
        if start is None and stop is None and quality == "SOURCE_ERROR":
            uncertain.append(dict(id=seq, reason=quality, lane=lane, revisit="NO_WINDOW"))
            continue
        if type(start) is not int or type(stop) is not int or not 0 <= stop - start < MAX_WINDOW:
            raise ValueError("Invalid server-label window")
        if quality == "CAPTURED":
            if meta["dtype"] != MT5_DTYPE or len(payload) != MT5_TICK.size * meta["rows"]:
                raise ValueError("Unexpected tick encoding")
            inside = {
                item[5] // 1000
                for item in MT5_TICK.iter_unpack(payload)
                if start <= item[5] // 1000 <= stop
            }
            if inside:
                for second in inside:
                    newer.setdefault(second, seq)
                continue
            quality = "NO_IN_WINDOW_TICK"
        hits = [newer[s] for s in range(start, stop + 1) if s in newer]
        uncertain.append(
            dict(
                id=seq,
                reason=quality,
                lane=lane,
                start_label=start,
                end_label=stop,
                revisit="LATER_TICKS_OBSERVED" if hits else "NO_LATER_TICK_OBSERVED",
                seconds_with_later_ticks=len(hits),
                newest_witness_id=max(hits, default=None),
            )
        )
    if not previous or not newest or previous_id is None:
        raise ValueError("Empty snapshot")
    if previous_id > 1:
        ids.append([1, previous_id - 1])
    return dict(
        as_of_utc=as_of.isoformat(),
        first_receipt=previous.isoformat(),
        last_receipt=newest.isoformat(),
        quality="UNVERIFIED_DST",
        verified_envelopes=sum(counts.values()),
        descending_chain_sha256=chain.hexdigest(),
        receipt_limit_seconds=RECEIPT_LIMIT,
        counts=dict(counts),
        missing_ids=ids[::-1],
        receipt_anomalies=gaps[::-1],
        uncertain=uncertain[::-1],
        revisits=dict(Counter(x["revisit"] for x in uncertain)),
        missing_tick_count=None,
        reason="No complete broker tick sequence or verified session calendar",
        canonical=False,
        acceptance=None,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("--as-of-utc", required=True)
    args = cli.parse_args()
    print(json.dumps(inspect_snapshot(args.snapshot, require_utc(args.as_of_utc))))

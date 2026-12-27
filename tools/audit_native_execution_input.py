"""Summarize private xChief CopyTicksRange coverage without emitting quote data."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from services.api.historical_study import TICK_FLAG_BID


def _price(raw: str) -> int:
    value = Decimal(raw) * 100
    if not value.is_finite() or value <= 0 or value != value.to_integral_value():
        raise ValueError("Expected a positive, on-grid price")
    return int(value)


def audit(ticks: Path, rates: Path) -> dict[str, object]:
    with ticks.open("rb") as stream:
        tick_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    native_raw = rates.read_bytes()
    native = json.loads(native_raw.decode("utf-8-sig"))
    minute_rows = native["M1"] if "M1" in native else native["m1"]
    reference = {
        int(row[0]): tuple(_price(str(value)) for value in row[1:5]) + (int(row[5]),)
        for row in minute_rows
    }
    if len(reference) != len(minute_rows):
        raise ValueError("Duplicate native M1 bar")
    minutes: dict[int, list[int]] = {}
    rows_by_h4: Counter[int] = Counter()
    total = ask_only = same_millis = 0
    previous = -1
    with ticks.open(encoding="ascii", newline="") as stream:
        for tick in csv.DictReader(stream):
            stamp = int(tick["native_msc"])
            bid, ask = _price(tick["bid"]), _price(tick["ask"])
            flags = int(tick["flags"])
            if stamp < previous or ask < bid or not 0 <= flags <= 2**32 - 1:
                raise ValueError("Tick order, quote, or flags violate the native input contract")
            has_bid_volume = bool(flags & TICK_FLAG_BID)
            ask_only += bool(flags & 4) and not has_bid_volume
            same_millis += stamp == previous
            total += 1
            previous = stamp
            label = stamp // 60_000 * 60
            rows_by_h4[stamp // 14_400_000] += 1
            minute = minutes.setdefault(label, [bid, bid, bid, bid, 0, 0])
            minute[1] = max(minute[1], bid)
            minute[2] = min(minute[2], bid)
            minute[3] = bid
            minute[4] += has_bid_volume
            minute[5] += 1
    shared = reference.keys() & minutes.keys()
    return {
        "archived_tick_sha256": tick_digest,
        "native_rate_sha256": hashlib.sha256(native_raw).hexdigest(),
        "data_status": "UNVERIFIED_DST",
        "quote_rows": total,
        "ask_flag_without_bid_flag": ask_only,
        "equal_millisecond_rows": same_millis,
        "native_minutes": len(reference),
        "shared_minutes": len(shared),
        "minutes_only_in_ticks": len(minutes.keys() - reference.keys()),
        "minutes_only_in_native_rates": len(reference.keys() - minutes.keys()),
        "ohlc_mismatch_minutes": sum(
            tuple(minutes[stamp][:4]) != reference[stamp][:4] for stamp in shared
        ),
        "bid_flag_volume_mismatch_minutes": sum(
            minutes[stamp][4] != reference[stamp][4] for stamp in shared
        ),
        "all_rows_volume_mismatch_minutes": sum(
            minutes[stamp][5] != reference[stamp][4] for stamp in shared
        ),
        "h4_windows": len(rows_by_h4),
        "h4_windows_exceeding_current_50000_tick_limit": sum(
            count > 50_000 for count in rows_by_h4.values()
        ),
        "peak_h4_quote_rows": max(rows_by_h4.values(), default=0),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticks", type=Path)
    parser.add_argument("rates", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.ticks, args.rates), sort_keys=True))


if __name__ == "__main__":
    main()

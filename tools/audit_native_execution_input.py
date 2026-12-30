"""Summarize private xChief CopyTicksRange coverage without emitting quote data."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from packages.data.bars import MT5_BID_CHANGED


def _price(raw: str) -> int:
    value = Decimal(raw) * 100
    if not value.is_finite() or value <= 0 or value != value.to_integral_value():
        raise ValueError("Expected a positive, on-grid price")
    return int(value)


def _h4_audit(
    rows: list[list[object]], minutes: dict[int, list[int]], matching: set[int]
) -> dict[str, object]:
    h4 = {int(str(row[0])): tuple(_price(str(value)) for value in row[1:5]) for row in rows}
    if len(h4) != len(rows) or any(stamp % 14_400 for stamp in h4):
        raise ValueError("Duplicate or off-grid native H4 bar")
    complete: list[int] = []
    incomplete_minutes = mismatched_h4 = 0
    by_day: dict[str, list[int]] = {}
    for stamp, prices in sorted(h4.items()):
        day = datetime.fromtimestamp(stamp, UTC).date().isoformat()
        by_day.setdefault(day, []).append(stamp)
        window = range(stamp, stamp + 14_400, 60)
        if not all(minute in matching for minute in window):
            incomplete_minutes += 1
            continue
        observed = (
            minutes[stamp][0],
            max(minutes[minute][1] for minute in window),
            min(minutes[minute][2] for minute in window),
            minutes[window[-1]][3],
        )
        if observed != prices:
            mismatched_h4 += 1
            continue
        complete.append(stamp)
    runs: list[dict[str, int]] = []
    for stamp in complete:
        if runs and runs[-1]["through_label_s"] == stamp:
            runs[-1]["through_label_s"] = stamp + 14_400
            runs[-1]["h4_count"] += 1
        else:
            runs.append({"from_label_s": stamp, "through_label_s": stamp + 14_400, "h4_count": 1})
    complete_set = set(complete)
    return {
        "native_h4_count": len(h4),
        "h4_with_missing_or_mismatched_m1": incomplete_minutes,
        "h4_ohlc_mismatch": mismatched_h4,
        "h4_complete": len(complete),
        "consecutive_segments_in_broker_labels": runs,
        "whole_day_selection_candidates": [
            day
            for day, labels in by_day.items()
            if complete_set.issuperset(labels)
            and labels[-1] - labels[0] == 14_400 * (len(labels) - 1)
        ],
    }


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
            has_bid_volume = bool(flags & MT5_BID_CHANGED)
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
    matching = {stamp for stamp in shared if tuple(minutes[stamp][:5]) == reference[stamp]}
    h4 = native.get("H4", native.get("h4"))
    return {
        "h4_admission_preflight": _h4_audit(h4, minutes, matching) if h4 is not None else None,
        "execution_admitted": False,
        "execution_prerequisites": [
            "INDEPENDENT_CLOCK_REVIEW",
            "INDEPENDENT_MINUTE_QUOTE_COUNTS",
            "DATED_SAME_ACCOUNT_COST_AND_ROLLOVER_EVIDENCE",
        ],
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

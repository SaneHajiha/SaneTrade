"""Compare saved xChief tick ordering and H4 aggregation with native CopyRates."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


def audit(ticks: Path, rates: Path) -> dict[str, Any]:
    reference = {
        row[0]: [round(value * 100) for value in row[1:5]] + [row[5]]
        for row in json.loads(rates.read_text(encoding="utf-8-sig"))["h4"]
    }
    counts: Counter[str] = Counter()
    flags: Counter[int] = Counter()
    bars: dict[str, dict[int, list[int]]] = {
        name: {}
        for name in (
            "bid_all",
            "bid_flag",
            "quote_flags",
            "trade_flags",
            "bid_changes",
            "bid_reversed_equal_millisecond",
            "ask_all",
            "last_positive",
            "bid_exact_dedup",
        )
    }
    previous_msc, previous_bid = -1, 0
    same_time: set[tuple[str, ...]] = set()
    with ticks.open(encoding="ascii", newline="") as stream:
        for row in csv.DictReader(stream):
            msc = int(row["native_msc"])
            bid, ask, last = (round(float(row[name]) * 100) for name in ("bid", "ask", "last"))
            flag = int(row["flags"])
            counts["rows"] += 1
            flags[flag] += 1
            if msc < previous_msc:
                counts["backward_timestamp"] += 1
            if msc == previous_msc:
                counts["equal_millisecond"] += 1
                counts["equal_millisecond_changed_bid"] += bid != previous_bid
            else:
                same_time.clear()
            payload = tuple(row.values())
            repeated = payload in same_time
            same_time.add(payload)
            counts["identical_at_millisecond"] += repeated
            counts["on_hour_boundary"] += msc % 3_600_000 == 0
            stamp = msc // 14_400_000 * 14_400
            choices = (
                ("bid_all", bid),
                ("ask_all", ask),
                ("last_positive", last),
                ("bid_reversed_equal_millisecond", bid),
                ("bid_flag", bid if flag & 2 else 0),
                ("quote_flags", bid if flag & 6 else 0),
                ("trade_flags", bid if flag & 24 else 0),
                ("bid_changes", bid if bid != previous_bid else 0),
                ("bid_exact_dedup", bid if not repeated else 0),
            )
            previous_msc, previous_bid = msc, bid
            for name, price in choices:
                if price <= 0:
                    continue
                bar = bars[name].setdefault(stamp, [price, price, price, price, 0, msc, msc])
                if msc < bar[5] or (name == "bid_reversed_equal_millisecond" and msc == bar[5]):
                    bar[0], bar[5] = price, msc
                bar[1] = max(bar[1], price)
                bar[2] = min(bar[2], price)
                if msc > bar[6] or (name != "bid_reversed_equal_millisecond" and msc == bar[6]):
                    bar[3], bar[6] = price, msc
                bar[4] += 1
    summaries = {}
    for mode, observed in bars.items():
        common = sorted(reference.keys() & observed.keys())
        mismatches = [
            [observed[stamp][index] - reference[stamp][index] for index in range(5)]
            for stamp in common
        ]
        summaries[mode] = {
            "shared_h4": len(common),
            "mismatch_ohlc_volume": [
                sum(delta[index] != 0 for delta in mismatches) for index in range(5)
            ],
            "max_abs_delta_ohlc_volume": [
                max((abs(delta[index]) for delta in mismatches), default=0) for index in range(5)
            ],
            "signed_volume_delta_range": [
                min((delta[4] for delta in mismatches), default=0),
                max((delta[4] for delta in mismatches), default=0),
            ],
        }
    return {"rows": dict(counts), "flag_histogram": dict(flags), "comparison": summaries}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticks", type=Path)
    parser.add_argument("rates", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.ticks, args.rates), sort_keys=True))


if __name__ == "__main__":
    main()

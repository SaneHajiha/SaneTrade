"""Verify whole minutes and rollups against the independently queried MT5 bars."""

import argparse
import csv
import json
from pathlib import Path

FRAMES = {"M1": 60, "M15": 900, "H1": 3600, "H4": 14400}


def audit(ticks: Path, rates: Path) -> dict[str, dict[str, object]]:
    minute_bars: dict[int, list[int]] = {}
    with ticks.open(encoding="ascii", newline="") as stream:
        for row in csv.DictReader(stream):
            stamp = int(row["native_msc"]) // 60000 * 60
            price = round(float(row["bid"]) * 100)
            with_bid_flag = bool(int(row["flags"]) & 2)
            bar = minute_bars.setdefault(stamp, [price, price, price, price, 0])
            bar[1] = max(bar[1], price)
            bar[2] = min(bar[2], price)
            bar[3] = price
            bar[4] += with_bid_flag
    available = json.loads(rates.read_text(encoding="utf-8-sig"))
    result: dict[str, dict[str, object]] = {}
    for frame, width in FRAMES.items():
        rolled: dict[int, list[int]] = {}
        for stamp, (op, hi, lo, cl, count) in sorted(minute_bars.items()):
            bar = rolled.setdefault(stamp // width * width, [op, hi, lo, cl, 0])
            bar[1], bar[2], bar[3] = max(bar[1], hi), min(bar[2], lo), cl
            bar[4] += count
        references = {
            row[0]: [round(value * 100) for value in row[1:5]] + [row[5]]
            for row in available[frame]
        }
        common = rolled.keys() & references.keys()
        result[frame] = {
            "shared": len(common),
            "only_native": len(references.keys() - common),
            "only_derived": len(rolled.keys() - common),
            "mismatch_ohlc_and_bid_count": [
                sum(rolled[stamp][index] != references[stamp][index] for stamp in common)
                for index in range(5)
            ],
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticks", type=Path)
    parser.add_argument("rates", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.ticks, args.rates), sort_keys=True))


if __name__ == "__main__":
    main()

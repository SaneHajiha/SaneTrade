"""Replay one private week through the production bar builder; print aggregate evidence."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import groupby
from pathlib import Path

from packages.data.bars import ClockSegment, QuoteTick, build_bars
from tools.audit_native_execution_input import _price

FRAMES = ("M1", "H4")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def replay(ticks: Path, rates: Path, label: str, offset: int) -> dict[str, object]:
    first_label = datetime.fromisoformat(label).replace(tzinfo=UTC)
    offset_delta = timedelta(seconds=offset)
    start = first_label - offset_delta
    end = start + timedelta(days=7)
    clock = (ClockSegment(start, end, offset),)
    raw_rates = rates.read_bytes()
    native = json.loads(raw_rates)
    derived: dict[str, dict[int, tuple[int, ...]]] = {frame: {} for frame in FRAMES}
    with ticks.open(encoding="ascii", newline="") as stream:
        groups = groupby(csv.DictReader(stream), lambda row: int(row["native_msc"]) // 14_400_000)
        previous = -1
        for label4h, group in groups:
            if label4h <= previous:
                raise ValueError("Nonmonotonic archived H4 groups")
            previous = label4h
            quotes = [
                QuoteTick(
                    EPOCH + timedelta(milliseconds=int(row["native_msc"])) - offset_delta,
                    sequence,
                    _price(row["bid"]),
                    _price(row["ask"]),
                    int(row["flags"]),
                )
                for sequence, row in enumerate(group)
            ]
            if any(a.event_time > b.event_time for a, b in zip(quotes, quotes[1:], strict=False)):
                raise ValueError("Nonmonotonic archived quote timestamps")
            if quotes[0].event_time < start or quotes[-1].event_time >= end:
                raise ValueError("Archived quote outside the half-open week")
            for frame in FRAMES:
                for bar in build_bars(quotes, frame=frame, clock=clock, available_through=end):
                    stamp = int(bar.opens_utc.timestamp()) + offset
                    if stamp in derived[frame] or stamp // 14_400 != label4h:
                        raise ValueError("Misaligned canonical bar")
                    derived[frame][stamp] = (
                        bar.open_ticks,
                        bar.high_ticks,
                        bar.low_ticks,
                        bar.close_ticks,
                        bar.volume,
                    )
    reported: dict[str, object] = {}
    for frame in FRAMES:
        source = {
            row[0]: (*(_price(str(value)) for value in row[1:5]), row[5]) for row in native[frame]
        }
        if len(source) != len(native[frame]):
            raise ValueError("Duplicate independently queried bar")
        step = 60 if frame == "M1" else 14_400
        bars = derived[frame]
        shared = bars.keys() & source.keys()
        stamps = sorted(bars)
        reported[frame] = {
            "shared": len(shared),
            "only_broker": len(source.keys() - shared),
            "only_derived": len(bars.keys() - shared),
            "ohlc_and_volume_mismatches": [
                sum(source[stamp][index] != bars[stamp][index] for stamp in shared)
                for index in range(5)
            ],
            "sparse_gap_counts": Counter(
                (right - left) // step - 1
                for left, right in zip(stamps, stamps[1:], strict=False)
                if right - left > step
            ),
            "rollup_sha256": hashlib.sha256(
                json.dumps(sorted(bars.items()), separators=(",", ":")).encode()
            ).hexdigest(),
        }
    with ticks.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "week": label,
        "offset_seconds": offset,
        "rates_sha256": hashlib.sha256(raw_rates).hexdigest(),
        "tick_sha256": digest,
        "bars": reported,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticks", type=Path)
    parser.add_argument("rates", type=Path)
    parser.add_argument("--broker-week", required=True)
    parser.add_argument("--offset-seconds", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(replay(args.ticks, args.rates, args.broker_week, args.offset_seconds)))


if __name__ == "__main__":
    main()

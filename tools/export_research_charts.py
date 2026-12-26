"""Publish candle-only, immutable research snapshots from a private MT5 export."""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

type Bar = tuple[int, float, float, float, float]


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def m1_rows(path: Path) -> Iterable[Bar]:
    with path.open(encoding="ascii", newline="") as stream:
        for row in csv.DictReader(stream):
            yield (
                int(row["native_minute"]),
                float(row["open_bid"]),
                float(row["high_bid"]),
                float(row["low_bid"]),
                float(row["close_bid"]),
            )


def export(
    target: Path,
    dataset: str,
    inputs: list[Path],
    rows: Iterable[Bar],
    *,
    h4_checked: bool = False,
) -> int:
    if dataset == "xchief-h4-native":
        frame, provenance, quality = "H4", "XCHIEF_NATIVE_H4", "BROKER_H4_UNVERIFIED_DST"
    else:
        frame, provenance, quality = "M1", "XCHIEF_DERIVED_M1", "H4_CLOSE_AND_VOLUME_MISMATCH"
        if h4_checked:
            quality = "H4_PRICE_MATCH_M1_UNVERIFIED"
    hashes = [checksum(path) for path in inputs]
    days: dict[str, list[dict[str, int | float]]] = defaultdict(list)
    last = -1
    for stamp, op, hi, lo, cl in rows:
        if stamp <= last or stamp % (14400 if frame == "H4" else 60):
            raise ValueError("Invalid source candle order or boundary")
        last = stamp
        # Decode an epoch-shaped broker label without interpreting it as UTC.
        day = datetime.fromtimestamp(stamp, UTC).date().isoformat()
        days[day].append({"time": stamp, "open": op, "high": hi, "low": lo, "close": cl})
    for day, candles in days.items():
        payload = {
            "provenance": provenance,
            "symbol": "XAUUSD.p",
            "time_basis": "UNVERIFIED_DST",
            "quality": quality,
            "input_sha256": hashes,
            "candles": candles,
        }
        data = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        directory = target / dataset / "XAUUSD.p" / frame / day
        directory.mkdir(parents=True, exist_ok=False)
        (directory / (hashlib.sha256(data).hexdigest() + ".json")).write_bytes(data)
    return sum(map(len, days.values()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mt5_export", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--march-directory", default="private-native-march-weeks")
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False)
    counts = {}
    march = args.mt5_export / args.march_directory
    status = json.loads((march / "status.json").read_text(encoding="utf-8-sig"))
    if status["state"] != "done":
        raise ValueError("March export is incomplete")
    windows = {window["week_label"]: window for window in status["windows"]}
    for week, name in (("2026-03-02", "spring_before"), ("2026-03-16", "spring_after")):
        raw = march / (week + ".native.csv")
        window = windows[week]
        if window["raw_sha256"] != checksum(raw):
            raise ValueError("Tick snapshot hash mismatch")
        derived = raw.with_name(week + ".derived-m1.csv")
        native = args.mt5_export / "history-private-spring" / (name + ".json")
        rows: list[Bar] = []
        for stamp, op, hi, lo, cl, *_ in json.loads(native.read_text(encoding="utf-8-sig"))["h4"]:
            rows.append((stamp, op, hi, lo, cl))
        counts[week] = {
            "H4": export(args.output, "xchief-h4-native", [native], rows),
            "M1": export(
                args.output,
                "xchief-m1-derived",
                [raw, derived],
                m1_rows(derived),
                h4_checked=window["h4_matched"] == window["h4_overlap"] == 30,
            ),
        }
    for name in ("autumn_before", "autumn_after"):
        native = args.mt5_export / "history-private" / (name + ".json")
        rows = [
            (stamp, op, hi, lo, cl)
            for stamp, op, hi, lo, cl, *_ in json.loads(native.read_text(encoding="utf-8-sig"))[
                "h4"
            ]
        ]
        counts[name] = {"H4": export(args.output, "xchief-h4-native", [native], rows)}
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()

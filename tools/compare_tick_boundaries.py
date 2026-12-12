"""Verify an enlarged native history request preserves the first export in sequence."""

import argparse
import csv
import json
from pathlib import Path


def compare(original: Path, expanded: Path) -> dict[str, int | bool]:
    with (
        original.open(encoding="ascii", newline="") as old,
        expanded.open(encoding="ascii", newline="") as new,
    ):
        existing, observed = csv.reader(old), csv.reader(new)
        if next(existing) != next(observed):
            raise ValueError("Tick schemas differ")
        previous = next(existing, None)
        retained = 0
        last_second_additions = 0
        other_additions = 0
        for row in observed:
            if row == previous:
                retained += 1
                previous = next(existing, None)
            elif 3_599_000 < int(row[0]) % 3_600_000 < 3_600_000:
                last_second_additions += 1
            else:
                other_additions += 1
        return {
            "retained_in_original_order": retained,
            "unmatched_original_rows": int(previous is not None) + sum(1 for _ in existing),
            "additional_in_final_hour_second": last_second_additions,
            "additional_elsewhere": other_additions,
            "only_changed_by_last_second_recovery": previous is None and not other_additions,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("expanded", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.original, args.expanded), sort_keys=True))


if __name__ == "__main__":
    main()

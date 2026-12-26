"""Compare offline sanitized outputs from two engines without terminal access."""

import argparse
import csv
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

from packages.data.timebase import utc


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    sequence: int
    available_at: AwareDatetime
    kind: Literal["ENTRY", "EXIT", "NO_FILL", "BOX", "SIGNAL"]
    price_ticks: int | None
    net_minor: int | None


def _read(path: Path) -> dict[tuple[str, int], Event]:
    result: dict[tuple[str, int], Event] = {}
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("Oracle report exceeds the offline comparison limit")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for raw in csv.DictReader(stream):
            event = Event.model_validate({key: value or None for key, value in raw.items()})
            previous = (event.candidate, event.sequence - 1)
            key = (event.candidate, event.sequence)
            if (
                key in result
                or event.sequence < 1
                or (event.sequence > 1 and previous not in result)
                or (previous in result and result[previous].available_at > event.available_at)
            ):
                raise ValueError("Invalid Oracle event order")
            result[key] = event.model_copy(update={"available_at": utc(event.available_at)})
    if not 3 <= len({key[0] for key in result}) <= 5:
        raise ValueError("Offline parity requires three to five candidates")
    return result


def compare(reference: Path, independent: Path) -> dict[str, int]:
    left, right = _read(reference), _read(independent)
    return {
        "common": len(left.keys() & right.keys()),
        "missing_from_oracle": len(left.keys() - right.keys()),
        "extra_in_oracle": len(right.keys() - left.keys()),
        "different": sum(left[key] != right[key] for key in left.keys() & right.keys()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("independent", type=Path)
    args = parser.parse_args()
    try:
        report = compare(args.reference, args.independent)
    except (OSError, ValueError):
        raise SystemExit("Invalid sanitized oracle input") from None
    print(json.dumps(report, indent=2))
    raise SystemExit(1 if any(value for name, value in report.items() if name != "common") else 0)

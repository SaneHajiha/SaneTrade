"""Fetch one bounded month from the official Treasury feed and retain its exact digest."""

import argparse
import http.client
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from packages.data.treasury_snapshot import HOST, MAX_BYTES, endpoint, parse_treasury_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("month", help="YYYYMM")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    path = endpoint(args.month)
    with closing(http.client.HTTPSConnection(HOST, timeout=12)) as connection:
        connection.request("GET", path, headers={"Accept": "application/atom+xml, application/xml"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise OSError(f"Treasury feed returned HTTP {response.status}")
            raw = response.read(MAX_BYTES + 1)
    snapshot = parse_treasury_snapshot(raw, args.month, datetime.now(UTC))
    with args.output.open("x", encoding="utf-8") as file:
        file.write(snapshot.model_dump_json(indent=2) + "\n")
    print(f"{len(snapshot.observations)} observations, SHA256 {snapshot.source_sha256}")


if __name__ == "__main__":
    main()

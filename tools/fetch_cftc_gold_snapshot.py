"""Fetch a bounded CFTC Futures Only gold snapshot without inferring release times."""

import argparse
import calendar
import hashlib
import http.client
import json
import re
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from packages.data.timebase import utc

HOST = "publicreporting.cftc.gov"
DATASET = "72hh-3qpy"
CONTRACT = "088691"
REFERENCE = f"https://{HOST}/Commitments-of-Traders/Disaggregated-Futures-Only/{DATASET}"
PERIOD = "report_date_as_yyyy_mm_dd"
CODE = "cftc_contract_market_code"
FIELDS = ("open_interest_all", "m_money_positions_long_all", "m_money_positions_short_all")
CAP = 100_000


def endpoint(month: str) -> str:
    if not re.fullmatch(r"20\d{2}(0[1-9]|1[0-2])", month):
        raise ValueError("CFTC month must be YYYYMM")
    year, number = int(month[:4]), int(month[4:])
    last = calendar.monthrange(year, number)[1]
    lower, upper = f"{year}-{number:02d}-01", f"{year}-{number:02d}-{last}"
    query = urlencode(
        {
            "$where": (
                f"{CODE}='{CONTRACT}' AND {PERIOD} "
                f"between '{lower}T00:00:00' and '{upper}T00:00:00'"
            ),
            "$limit": 10,
            "$select": ",".join((PERIOD, CODE, *FIELDS)),
        }
    )
    return f"/resource/{DATASET}.json?{query}"


def normalize(raw: bytes, month: str, receipt: datetime) -> dict[str, Any]:
    path = endpoint(month)
    available = utc(receipt)
    if len(raw) > CAP:
        raise ValueError("CFTC response has exceeded the bounded size")
    entries = json.loads(raw)
    if not isinstance(entries, list) or not 1 <= len(entries) < 10:
        raise ValueError("Missing or potentially truncated CFTC rows")
    observations: dict[date, dict[str, int | str]] = {}
    for row in entries:
        if not isinstance(row, dict) or row.get(CODE) != CONTRACT:
            raise ValueError("Unexpected CFTC contract")
        label = row.get(PERIOD)
        if not isinstance(label, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T00:00:00(?:\.000)?", label
        ):
            raise ValueError("Invalid CFTC report date")
        day = date.fromisoformat(label[:10])
        if day.strftime("%Y%m") != month or day > available.date() or day in observations:
            raise ValueError("Duplicate or unexpected CFTC report date")
        values: dict[str, int | str] = {"observed_on": day.isoformat()}
        for field in FIELDS:
            value = row.get(field)
            if not isinstance(value, str) or not re.fullmatch(r"\d{1,12}", value):
                raise ValueError("CFTC positions require integer contract counts")
            values[field] = int(value)
        observations[day] = values
    return {
        "source": f"https://{HOST}{path}",
        "retrieval_reference": REFERENCE,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "provenance": "UNVERIFIED_VINTAGE",
        "release_at": None,
        "available_at": available.isoformat(),
        "contract_code": CONTRACT,
        "observations": [observations[key] for key in sorted(observations)],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("month", help="YYYYMM")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with closing(http.client.HTTPSConnection(HOST, timeout=12)) as connection:
        connection.request("GET", endpoint(args.month), headers={"Accept": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise OSError(f"CFTC feed returned HTTP {response.status}")
            raw = response.read(CAP + 1)
    snapshot = normalize(raw, args.month, datetime.now(UTC))
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(snapshot, indent=2) + "\n")
    print(f"{len(snapshot['observations'])} observations, SHA256 {snapshot['source_sha256']}")


if __name__ == "__main__":
    main()

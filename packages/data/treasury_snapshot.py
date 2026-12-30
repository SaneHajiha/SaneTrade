"""Published Treasury yields as a receipt-dated snapshot, with no vintage inference."""

import hashlib
import re
import xml.etree.ElementTree as ET  # noqa: S405 - bounded XML with DTD/entities rejected
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel

from packages.data.timebase import utc

HOST = "home.treasury.gov"
PATH = "/resource-center/data-chart-center/interest-rates/pages/xml"
RIGHTS_REFERENCE = "https://home.treasury.gov/treasury-daily-interest-rate-xml-feed"
MAX_BYTES = 1_000_000
ATOM = "{http://www.w3.org/2005/Atom}"
META = "{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}"
DATA = "{http://schemas.microsoft.com/ado/2007/08/dataservices}"
SERIES = {"BC_2YEAR": "US_TREASURY_NOMINAL_2Y", "BC_10YEAR": "US_TREASURY_NOMINAL_10Y"}


class Observation(BaseModel):
    observed_on: date
    series: str
    value_percent: Decimal


class TreasurySnapshot(BaseModel):
    source: str
    source_sha256: str
    retrieval_reference: str = RIGHTS_REFERENCE
    available_at: AwareDatetime
    release_at: None = None
    provenance: Literal["UNVERIFIED_VINTAGE"] = "UNVERIFIED_VINTAGE"
    observations: list[Observation]


def endpoint(month: str) -> str:
    if not re.fullmatch(r"20\d{2}(0[1-9]|1[0-2])", month):
        raise ValueError("Treasury month must be YYYYMM")
    return f"{PATH}?data=daily_treasury_yield_curve&field_tdr_date_value_month={month}"


def parse_treasury_snapshot(raw: bytes, month: str, receipt: datetime) -> TreasurySnapshot:
    path = endpoint(month)
    available = utc(receipt)
    if (
        not raw
        or len(raw) > MAX_BYTES
        or b"\0" in raw
        or b"<!DOCTYPE" in raw.upper()
        or b"<!ENTITY" in raw.upper()
    ):
        raise ValueError(
            "Treasury input must be bounded UTF-8 XML without declarations of entities"
        )
    tree = ET.fromstring(raw.decode("utf-8-sig"))  # noqa: S314 - input guards above
    if tree.tag != ATOM + "feed":
        raise ValueError("Unexpected Treasury feed")
    results: list[Observation] = []
    seen: set[date] = set()
    for entry in tree.findall(ATOM + "entry"):
        fields = entry.find(f"{ATOM}content/{META}properties")
        if fields is None:
            raise ValueError("Treasury entry has no properties")
        stamp = fields.findtext(DATA + "NEW_DATE") or ""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T00:00:00", stamp):
            raise ValueError("Invalid Treasury observation date")
        day = date.fromisoformat(stamp[:10])
        if day.strftime("%Y%m") != month or day > available.date() or day in seen:
            raise ValueError("Duplicate or out-of-period Treasury observation")
        seen.add(day)
        for field, series in SERIES.items():
            rate = (fields.findtext(DATA + field) or "").strip()
            if not rate:
                continue
            if not re.fullmatch(r"-?\d{1,3}(\.\d{1,8})?", rate):
                raise ValueError("Invalid Treasury rate")
            results.append(Observation(observed_on=day, series=series, value_percent=Decimal(rate)))
    if not results:
        raise ValueError("No matching Treasury rates")
    return TreasurySnapshot(
        source=f"https://{HOST}{path}",
        source_sha256=hashlib.sha256(raw).hexdigest(),
        available_at=available,
        observations=sorted(results, key=lambda row: (row.observed_on, row.series)),
    )

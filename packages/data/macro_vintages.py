"""Point-in-time macro evidence at the ingestion boundary. No provider or AI dependency."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc

type MacroFamily = Literal["CALENDAR", "COT", "DXY", "YIELDS"]
type ValueUnit = Literal["index", "contracts", "percent", "calendar_marker"]


@dataclass(frozen=True)
class MacroVintage:
    family: MacroFamily
    series: str
    period: str
    revision: int
    released_at: datetime
    received_at: datetime
    value: Decimal
    unit: ValueUnit
    source: str
    rights_reference: str
    provenance: Literal["SYNTHETIC", "UNVERIFIED"]

    def __post_init__(self) -> None:
        release, receipt = utc(self.released_at), utc(self.received_at)
        if (
            not self.series
            or not self.period
            or not self.source
            or not self.rights_reference
            or release > receipt
            or not self.value.is_finite()
            or type(self.revision) is not int
            or self.revision < 0
            or self.provenance not in ("SYNTHETIC", "UNVERIFIED")
        ):
            raise ValueError("Invalid macro vintage")
        object.__setattr__(self, "released_at", release)
        object.__setattr__(self, "received_at", receipt)

    @property
    def series_period(self) -> tuple[MacroFamily, str, str]:
        return self.family, self.series, self.period


def initial_vintages(
    records: Iterable[MacroVintage], *, as_of: datetime
) -> tuple[MacroVintage, ...]:
    """Resolve first-release values only, available after both release and receipt."""
    cutoff = utc(as_of)
    visible: dict[tuple[MacroFamily, str, str], MacroVintage] = {}
    for record in records:
        if record.revision != 0 or record.received_at > cutoff:
            continue
        key = record.series_period
        current = visible.setdefault(key, record)
        if current != record:
            raise ValueError("Conflicting first-release macro evidence")
    return tuple(visible[key] for key in sorted(visible))

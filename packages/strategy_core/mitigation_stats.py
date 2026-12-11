"""Censor closed and in-progress box versions when reporting mitigation duration."""

from dataclasses import dataclass
from datetime import datetime

from packages.data.timebase import utc
from packages.strategy_core.structure import StructureEvent


@dataclass(frozen=True)
class Duration:
    version: int
    seconds: float
    observed_mitigation: bool


@dataclass(frozen=True)
class MitigationReport:
    durations: tuple[Duration, ...]
    ambiguous_events: int
    observed_mitigations: int
    censored_versions: int


def describe(events: tuple[StructureEvent, ...], through: datetime) -> MitigationReport:
    horizon = utc(through)
    starts: dict[int, datetime] = {}
    durations = []
    ambiguous = 0
    for event in events:
        if event.available_at > horizon:
            break
        if event.kind == "MITIGATION_AMBIGUOUS":
            ambiguous += 1
        if event.box is None:
            continue
        version = event.box.version
        if event.kind in ("BOX_CREATED", "LIFT"):
            starts[version] = event.available_at
        if event.kind in ("BOX_CONFIRMED", "BOX_SUPERSEDED", "BOX_INVALIDATED", "BOX_EXPIRED"):
            start = starts.pop(version, None)
            if start is not None:
                durations.append(
                    Duration(
                        version,
                        (event.available_at - start).total_seconds(),
                        event.kind == "BOX_CONFIRMED",
                    )
                )
    durations.extend(
        Duration(key, (horizon - started).total_seconds(), False) for key, started in starts.items()
    )
    observed = sum(row.observed_mitigation for row in durations)
    return MitigationReport(tuple(durations), ambiguous, observed, len(durations) - observed)

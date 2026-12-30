"""Private, local simulation ledger. Does not read broker deals or route signals."""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.shadow_degradation import ShadowPolicy, ShadowReturn, shadow_degradation

type Disposition = Literal["SIMULATED", "REJECTED", "IGNORED"]


@dataclass(frozen=True)
class ShadowObservation:
    opportunity: str
    version: str
    observed_at: datetime
    available_at: datetime
    disposition: Disposition
    reason: str
    bid_ticks: int | None = None
    ask_ticks: int | None = None
    settled_r: Decimal | None = None

    def __post_init__(self) -> None:
        observed, available = utc(self.observed_at), utc(self.available_at)
        if (
            not self.opportunity
            or not self.version
            or not self.reason
            or observed > available
            or self.disposition not in ("SIMULATED", "REJECTED", "IGNORED")
            or (self.bid_ticks is None) != (self.ask_ticks is None)
            or (
                self.bid_ticks is not None
                and self.ask_ticks is not None
                and not 0 < self.bid_ticks <= self.ask_ticks
            )
            or (
                self.settled_r is not None
                and (
                    self.disposition != "SIMULATED"
                    or self.bid_ticks is None
                    or not self.settled_r.is_finite()
                )
            )
        ):
            raise ValueError("Invalid simulated shadow observation")
        object.__setattr__(self, "observed_at", observed)
        object.__setattr__(self, "available_at", available)


def _wire(document: object) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)


class ShadowLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS shadow_observation (
                    opportunity TEXT NOT NULL, version TEXT NOT NULL,
                    available TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (opportunity,version)
                );
                CREATE TABLE IF NOT EXISTS shadow_review (
                    digest TEXT PRIMARY KEY, payload TEXT NOT NULL
                );
            """)

    def record(self, observation: ShadowObservation) -> bool:
        encoded = _wire(asdict(observation))
        with closing(sqlite3.connect(self.path)) as db, db:
            inserted = db.execute(
                "INSERT INTO shadow_observation VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
                (
                    observation.opportunity,
                    observation.version,
                    str(observation.available_at),
                    encoded,
                ),
            ).rowcount
            if inserted:
                return True
            existing = db.execute(
                "SELECT payload FROM shadow_observation WHERE opportunity=? AND version=?",
                (observation.opportunity, observation.version),
            ).fetchone()
            if existing is None or existing[0] != encoded:
                raise ValueError("Conflicting shadow disposition for the same opportunity")
            return False

    def review(self, as_of: datetime, policy: ShadowPolicy) -> tuple[str, str]:
        """Checkpoint monitoring inputs and all dispositions visible at the cutoff."""
        cutoff = utc(as_of)
        tracks = (policy.champion_version, policy.challenger_version)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT payload FROM shadow_observation WHERE available<=? AND version IN (?,?) "
                "ORDER BY opportunity,version",
                (str(cutoff), *tracks),
            )
            pairs: dict[str, dict[str, tuple[datetime, Decimal]]] = {}
            evidence = []
            for (raw,) in rows:
                payload = json.loads(raw)
                evidence.append(payload)
                value = payload["settled_r"]
                if value is not None:
                    stamp = datetime.fromisoformat(payload["available_at"])
                    pairs.setdefault(payload["opportunity"], {})[payload["version"]] = (
                        stamp,
                        Decimal(value),
                    )
            settlements: dict[datetime, tuple[Decimal, Decimal]] = {}
            paired = 0
            for pair in pairs.values():
                if len(pair) != 2:
                    continue
                paired += 1
                first, second = (pair[version] for version in tracks)
                stamp = max(first[0], second[0])
                left, right = settlements.get(stamp, (Decimal(0), Decimal(0)))
                settlements[stamp] = left + first[1], right + second[1]
            series = [
                ShadowReturn(stamp, float(left), float(right))
                for stamp, (left, right) in sorted(settlements.items())
            ]
            report = _wire(
                {
                    "schema_version": 1,
                    "provenance": "SYNTHETIC",
                    "as_of": cutoff,
                    "policy": asdict(policy),
                    "paired_settlements": paired,
                    "dispositions": evidence,
                    "readings": [asdict(item) for item in shadow_degradation(series, policy)],
                }
            )
            digest = hashlib.sha256(report.encode()).hexdigest()
            db.execute(
                "INSERT INTO shadow_review VALUES(?,?) ON CONFLICT DO NOTHING", (digest, report)
            )
            return digest, report

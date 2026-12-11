"""Content-addressed research cache with separate structure and outcome namespaces."""

import hashlib
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from packages.strategy_core.structure import wire

type Stage = Literal["train", "validation", "oos"]
type Layer = Literal["structure", "outcome"]


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _require_hashes(*values: str) -> None:
    if not all(re.fullmatch(r"[a-f0-9]{64}", item) for item in values):
        raise ValueError("Cache identities require SHA-256 fingerprints")


@dataclass(frozen=True)
class Identity:
    layer: Layer
    stage: Stage
    digest: str


def structure_key(*, source: str, policy: str, version: str, stage: Stage) -> Identity:
    _require_hashes(source, policy, version)
    if stage not in ("train", "validation", "oos"):
        raise ValueError("Unknown cache data partition")
    return Identity(
        "structure",
        stage,
        _digest(
            wire(
                {
                    "schema": 1,
                    "layer": "structure",
                    "stage": stage,
                    "source": source,
                    "policy": policy,
                    "version": version,
                }
            )
        ),
    )


def outcome_key(
    *,
    structure: Identity,
    signal: str,
    exits: str,
    costs: str,
    resolver: str,
) -> Identity:
    _require_hashes(structure.digest, signal, exits, costs, resolver)
    if structure.layer != "structure":
        raise ValueError("Outcome cache requires a structure cache key")
    return Identity(
        "outcome",
        structure.stage,
        _digest(
            wire(
                {
                    "schema": 1,
                    "layer": "outcome",
                    "stage": structure.stage,
                    "structure": structure.digest,
                    "signal": signal,
                    "exits": exits,
                    "costs": costs,
                    "resolver": resolver,
                }
            )
        ),
    )


@dataclass(frozen=True)
class Usage:
    hits: int
    misses: int

    @property
    def hit_rate(self) -> float | None:
        total = self.hits + self.misses
        return self.hits / total if total else None


class ResearchCache:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS research_cache (
                layer TEXT NOT NULL, stage TEXT NOT NULL, key TEXT NOT NULL,
                value BLOB NOT NULL, payload_sha256 TEXT NOT NULL,
                PRIMARY KEY(layer, stage, key)
            )
        """)
        self._hits: dict[Layer, int] = {"structure": 0, "outcome": 0}
        self._misses: dict[Layer, int] = {"structure": 0, "outcome": 0}

    def usage(self, layer: Layer) -> Usage:
        return Usage(self._hits[layer], self._misses[layer])

    def close(self) -> None:
        self.conn.close()

    def get_or_compute(self, key: Identity, compute: Callable[[], bytes]) -> bytes:
        identity = (key.layer, key.stage, key.digest)

        def verify() -> bytes | None:
            row = self.conn.execute(
                """SELECT value,payload_sha256 FROM research_cache
                   WHERE layer=? AND stage=? AND key=?""",
                identity,
            ).fetchone()
            if row is None:
                return None
            payload = bytes(row[0])
            if _digest(payload) != row[1]:
                raise ValueError("Cached result checksum differs")
            return payload

        cached = verify()
        if cached is not None:
            self._hits[key.layer] += 1
            return cached
        self._misses[key.layer] += 1
        computed = compute()
        with self.conn:
            self.conn.execute(
                """INSERT INTO research_cache VALUES(?,?,?,?,?)
                   ON CONFLICT(layer,stage,key) DO NOTHING""",
                (*identity, computed, _digest(computed)),
            )
            accepted = verify()
            if accepted != computed:
                raise ValueError("Computations for the same cache key disagree")
        return computed

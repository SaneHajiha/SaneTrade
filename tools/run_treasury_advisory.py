"""Use the pinned loopback Ollama adapter with recent, public Treasury evidence only."""

import argparse
import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from packages.ai.gateway import Evidence, Policy, Provider
from packages.ai.providers import Ollama
from packages.ai.roles import route
from packages.data.timebase import utc
from packages.data.treasury_snapshot import HOST, MAX_BYTES, SERIES, TreasurySnapshot, endpoint


def public_treasury_evidence(snapshot: TreasurySnapshot, as_of: datetime) -> tuple[Evidence, ...]:
    at = utc(as_of)
    if not snapshot.observations or snapshot.available_at > at:
        return ()
    recent = max(row.observed_on for row in snapshot.observations)
    if snapshot.source != f"https://{HOST}{endpoint(recent.strftime('%Y%m'))}":
        raise ValueError("Treasury advisory requires the official source")
    if not timedelta() <= at.date() - recent <= timedelta(days=7):
        return ()
    rows = [row for row in snapshot.observations if row.observed_on == recent]
    ids = {row.series for row in rows}
    if not ids <= set(SERIES.values()) or len(rows) != len(ids):
        raise ValueError("Unexpected Treasury evidence")
    return tuple(
        Evidence(
            key=f"treasury-{row.series.rsplit('_', 1)[-1].lower()}-{recent}",
            available_at=snapshot.available_at,
            text=f"{row.series} {recent}: {row.value_percent}% (receipt-dated; vintage unknown).",
            source="PUBLIC",
            topic="macro",
        )
        for row in rows
    )


def advisory_snapshot(
    snapshot: TreasurySnapshot, provider: Provider, policy: Policy, *, as_of: datetime
) -> dict[str, object]:
    findings = route(
        provider,
        policy,
        public_treasury_evidence(snapshot, as_of),
        panel="live",
        through=as_of,
        news_near=False,
        volatility_high=False,
        max_latency_seconds=20,
    )
    return {
        "scope": "PUBLIC_MACRO_ADVISORY_ONLY",
        "decision": "ABSTAIN",
        "calibrated_probability": None,
        "source_sha256": snapshot.source_sha256,
        "review": asdict(findings),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--digest", required=True)
    args = parser.parse_args()
    with args.snapshot.open("rb") as stream:
        source = stream.read(MAX_BYTES + 1)
    if len(source) > MAX_BYTES:
        raise ValueError("Treasury snapshot is too large")
    snapshot = TreasurySnapshot.model_validate_json(source)
    policy = Policy(args.model, args.digest, Decimal(0), Decimal(0), 256, 8)
    result = advisory_snapshot(snapshot, Ollama(), policy, as_of=datetime.now(UTC))
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()

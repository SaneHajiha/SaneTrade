import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.strategy_core.shadow_degradation import ShadowPolicy
from packages.strategy_core.shadow_ledger import ShadowLedger, ShadowObservation


def test_shadow_ledger_audits_every_disposition_without_lookahead(tmp_path):
    path = tmp_path / "shadow.sqlite"
    ledger = ShadowLedger(path)
    start = datetime(2026, 11, 12, 10, tzinfo=UTC)
    policy = ShadowPolicy("champ", "test", 0.0, 0.002, 0.025, 4, 0.0, 4.0, 0.1)
    first = ShadowObservation(
        "shared", "champ", start, start, "SIMULATED", "SETTLED", 100, 105, Decimal("-.05")
    )
    assert ledger.record(first)
    assert not ShadowLedger(path).record(first)
    with pytest.raises(ValueError, match="Conflicting"):
        ledger.record(replace(first, reason="different"))
    ledger.record(
        ShadowObservation("missed", "test", start, start, "IGNORED", "LIVE_NOT_PERMITTED")
    )
    ledger.record(ShadowObservation("rejected", "champ", start, start, "REJECTED", "STOP_DISTANCE"))
    later = start + timedelta(seconds=2)
    ledger.record(replace(first, version="test", available_at=later, settled_r=Decimal(".04")))
    baseline = ledger.review(start, policy)
    assert json.loads(baseline[1])["paired_settlements"] == 0
    assert {row["disposition"] for row in json.loads(baseline[1])["dispositions"]} == {
        "SIMULATED",
        "IGNORED",
        "REJECTED",
    }
    digest, report = ledger.review(later, policy)
    assert (digest, report) == ShadowLedger(path).review(later, policy)
    assert json.loads(report)["readings"][0]["alert"]
    assert json.loads(report)["policy"]["champion_version"] == "champ"
    assert ledger.review(start, policy) == baseline

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from packages.strategy_core.research_rules import ClosedObservation, ResearchRules, evaluate_rules
from services.api.data_center import research_month
from services.api.probability_readiness import ProbabilityReadiness


def test_research_rule_contract_preserves_missing_and_provenance():
    raw = {
        "schema_version": 1,
        "entry": {
            "combine": "all",
            "conditions": [
                {"kind": "numeric", "metric": "atr_ticks", "op": "ge", "ticks": 10},
                {"kind": "structure", "flag": "bos", "expected": True},
            ],
        },
        "exit": {
            "combine": "any",
            "conditions": [
                {"kind": "numeric", "metric": "spread_ticks", "op": "gt", "ticks": 4},
                {"kind": "structure", "flag": "choch", "expected": True},
            ],
        },
    }
    rules = ResearchRules.model_validate(raw)
    observed = ClosedObservation.model_validate(
        {
            "provenance": "UNVERIFIED_DST",
            "metrics": {"atr_ticks": 12, "spread_ticks": 5},
            "structure": {},
        }
    )
    result = evaluate_rules(rules, observed)
    assert result.provenance == "UNVERIFIED_DST"
    assert result.entry.outcome == "MISSING" and result.entry.missing == ["bos"]
    assert result.exit.outcome == "MATCH"
    invalid = json.loads(json.dumps(raw))
    invalid["entry"]["conditions"][0]["op"] = "evaluate"
    with pytest.raises(ValidationError):
        ResearchRules.model_validate(invalid)
    with pytest.raises(ValidationError):
        ClosedObservation.model_validate(
            {
                "provenance": "VERIFIED_REAL",
                "metrics": {},
                "structure": {},
            }
        )


def test_readiness_contract_does_not_invent_probabilities():
    contract = TypeAdapter(ProbabilityReadiness)
    assert (
        contract.validate_python({"level": "L0", "reason": "MODEL_UNAVAILABLE"}).probability is None
    )
    valid = {
        "level": "L1",
        "provenance": "SYNTHETIC",
        "probability": 0.52,
        "lower": 0.4,
        "upper": 0.7,
        "sample_size": 30,
    }
    assert contract.validate_python(valid).level == "L1"
    with pytest.raises(ValidationError):
        contract.validate_python({**valid, "probability": 0.9})
    with pytest.raises(ValidationError):
        contract.validate_python({**valid, "level": "L2"})
    assert (
        contract.validate_python(
            {
                **valid,
                "level": "L2",
                "model_sha256": "a" * 64,
                "calibration_sha256": "b" * 64,
            }
        ).level
        == "L2"
    )
    with pytest.raises(ValidationError):
        contract.validate_python({"level": "L0", "reason": "MODEL_UNAVAILABLE", "probability": 0.5})


def test_research_catalog_verifies_hash_before_counting(tmp_path: Path):
    root = tmp_path / "xchief-h4-native/XAUUSD.p/H4"
    source = {
        "provenance": "XCHIEF_NATIVE_H4",
        "symbol": "XAUUSD.p",
        "time_basis": "UNVERIFIED_DST",
        "input_sha256": ["b" * 64],
        "quality": "BROKER_H4_UNVERIFIED_DST",
        "candles": [
            {
                "time": stamp,
                "open": 9,
                "high": 12,
                "low": 8,
                "close": 10,
            }
            for stamp in (1773619200, 1773648000)
        ],
    }
    healthy = root / "2026-03-16"
    healthy.mkdir(parents=True)
    raw = json.dumps(source).encode()
    (healthy / (hashlib.sha256(raw).hexdigest() + ".json")).write_bytes(raw)
    invalid = root / "2026-03-17"
    invalid.mkdir()
    (invalid / ("a" * 64 + ".json")).write_bytes(raw)
    native, derived = research_month(tmp_path, 2026, 3)
    assert (native.valid_snapshots, native.rejected_snapshots, native.candles) == (1, 1, 2)
    assert native.missing_slots_inside_snapshots == 1
    assert native.time_basis == "UNVERIFIED_DST" and derived.candles == 0


def test_multi_bar_availability_prefix_and_causality():
    from packages.strategy_core.research_rules import RuleTape, replay_rules

    condition = {"kind": "numeric", "metric": "close_ticks", "op": "gt", "ticks": 5, "lag": 1}
    group = {"conditions": [condition], "combine": "all"}
    rules = ResearchRules.model_validate({"schema_version": 1, "entry": group, "exit": group})
    bars = [
        dict(
            closed_at=f"2026-03-16T0{i}:00:00Z",
            available_at=f"2026-03-16T0{i}:01:00Z",
            metrics={"close_ticks": p},
            structure={},
            provenance="UNVERIFIED_DST",
        )
        for i, p in enumerate([8, 2, 9, 10])
    ]
    tape = RuleTape.model_validate(dict(bars=bars, through=bars[3]["available_at"]))
    full = replay_rules(rules, tape)
    assert [step.event for step in full.steps] == ["MISSING", "ENTER", "HOLD", "EXIT"]
    for i in range(len(bars)):
        cutoff = RuleTape.model_validate(dict(bars=bars, through=bars[i]["closed_at"]))
        assert replay_rules(rules, cutoff).steps == full.steps[:i]
    for bad in [
        bars[::-1],
        [bars[0]] * 2,
        [bars[0], dict(bars[1], provenance="SYNTHETIC")],
        [dict(bars[1], available_at=bars[0]["available_at"])],
    ]:
        with pytest.raises(ValidationError):
            RuleTape.model_validate(dict(bars=bad, through=bars[-1]["available_at"]))
    for invalid in [-1, 65, True]:
        with pytest.raises(ValidationError):
            ResearchRules.model_validate(
                {
                    "schema_version": 1,
                    "entry": dict(group, conditions=[dict(condition, lag=invalid)]),
                    "exit": group,
                }
            )


def test_approval_expiration_boundary_is_exclusive(tmp_path: Path) -> None:
    from secrets import token_bytes

    from services.api.research_approval import ResearchApprovals

    approvals = ResearchApprovals(tmp_path / "synthetic-approvals.sqlite3", token_bytes(32))
    label = "a" * 64
    expired = approvals.issue("fixture-owner", label, 100, 2, 60, 10)
    assert not approvals.consume(expired, "fixture-owner", label, 100, 60)
    valid = approvals.issue("fixture-owner", label, 100, 2, 120, 61)
    assert not approvals.consume(valid, "fixture-owner", label, 103, 119)
    assert approvals.consume(valid, "fixture-owner", label, 102, 119)
    assert not approvals.consume(valid, "fixture-owner", label, 102, 119)

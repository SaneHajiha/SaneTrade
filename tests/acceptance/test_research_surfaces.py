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

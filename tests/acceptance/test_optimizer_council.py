import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from packages.ai.council import ROLES, review
from packages.ai.gateway import Completion, Evidence, Policy, Prompt, Request
from packages.strategy_core.optimizer import OptimizationPlan, ParameterRow, optimize_grid


def score(candidate: ParameterRow, sample: tuple[float, ...]) -> float:
    probe = dict(candidate)["x"]
    return -sum((probe - value) ** 2 for value in sample)


def test_synthetic_grid_parallel_checkpoint_and_holdout_barrier() -> None:
    plan = OptimizationPlan(
        "synthetic-study",
        "train",
        247,
        ((("x", 1.0),), (("x", 2.0),), (("x", 3.0),), (("x", 2.0),)),
    )
    sample = (2.0, 2.0, 2.0)
    identity = "a" * 64
    part = optimize_grid(plan, sample, score, evaluator_sha256=identity, budget=1, workers=1)
    resumed = optimize_grid(
        plan,
        sample,
        score,
        evaluator_sha256=identity,
        budget=2,
        workers=2,
        resume=part,
    )
    whole = optimize_grid(plan, sample, score, evaluator_sha256=identity, budget=3, workers=1)
    assert resumed == whole and len(whole.scores) == 3
    assert dict(whole.scores)[(("x", 2.0),)] == 0
    with pytest.raises(ValueError, match="pinned"):
        optimize_grid(
            plan, (3.0,), score, evaluator_sha256=identity, budget=1, workers=1, resume=part
        )
    wrong = OptimizationPlan("synthetic-oos", "oos", 1, plan.candidates)
    with pytest.raises(ValueError, match="partition"):
        optimize_grid(wrong, sample, score, evaluator_sha256=identity, budget=1, workers=1)


def test_synthetic_shared_council_budget_and_nonprobabilistic_opinions() -> None:
    now = datetime(2026, 3, 16, tzinfo=UTC)
    prompt = Prompt("fixture-v1", hashlib.sha256(b"Synthetic.").hexdigest(), "Synthetic.")
    policy = Policy("fixture", "a" * 64, Decimal("0.05"), Decimal("0.01"), 256, 2)
    evidence = (Evidence("now", now, "Synthetic.", "SYNTHETIC"),)

    def fixture(request: Request) -> Completion:
        stance = request.role if request.role in ("bull", "bear") else "neutral"
        return Completion(
            json.dumps(
                {
                    "stance": stance,
                    "statement_fa": "نمونهٔ مصنوعی",
                    "evidence_ids": ["now"],
                }
            ),
            policy.model_digest,
            Decimal("0.01"),
        )

    result = review(
        provider=fixture,
        policy=policy,
        prompts=dict.fromkeys(ROLES, prompt),
        evidence=evidence,
        through=now,
    )
    assert result.status == "complete" and result.categorical_agreement == "disagreement"
    assert result.cost == Decimal("0.05")

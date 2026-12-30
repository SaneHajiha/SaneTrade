from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from packages.ai.prospective_design import (
    ProspectiveOutcome,
    ProspectivePlan,
    approximate_arm_size,
    review_counts,
)


def test_prospective_synthetic_outcomes_need_frozen_model_and_both_arms():
    start = datetime(2026, 11, 12, 10, tzinfo=UTC)
    first = start + timedelta(days=1)
    plan = ProspectivePlan("b" * 64, 27, start, first, 3)
    outcomes = tuple(
        ProspectiveOutcome(
            key,
            plan.version_sha256,
            plan.allocate(key, first),
            first,
            first + timedelta(seconds=1),
            i % 3 == 0,
        )
        for i in range(32)
        for key in (f"{i:064x}",)
    )
    assert review_counts(plan, ()) is None and review_counts(plan, outcomes[:1]) is None
    reviewed = review_counts(plan, outcomes)
    assert reviewed is not None
    assert sum(total for _, total in reviewed.values()) == 32
    with pytest.raises(ValueError, match="prospective"):
        plan.allocate(outcomes[0].witness_id, start)
    with pytest.raises(ValueError, match="preregistered"):
        review_counts(plan, (*outcomes, outcomes[0]))
    with pytest.raises(ValueError, match="preregistered"):
        review_counts(plan, (replace(outcomes[0], version_sha256="c" * 64),))


def test_power_assumptions_are_explicit_and_smaller_effect_requires_more_data():
    assert approximate_arm_size(0.5, 0.6, alpha=0.05, power=0.8) == 388
    assert approximate_arm_size(0.5, 0.55, alpha=0.05, power=0.8) > 388

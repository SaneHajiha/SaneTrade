from decimal import Decimal

import pytest

from tools.run_replay_null_family import _family_state, replay_null_study


def test_replay_null_family_keeps_unknown_trials_and_does_not_promote() -> None:
    alpha = Decimal("0.05")
    assert (
        _family_state(
            {"momentum": alpha, "range_break": Decimal("0.5"), "mean_reversion": None}, alpha
        )
        is True
    )
    assert (
        _family_state(
            {"momentum": Decimal("0.5"), "range_break": Decimal("0.5"), "mean_reversion": None},
            alpha,
        )
        is None
    )
    result = replay_null_study(seed=801, families=2, draws=64, alpha=alpha, confidence=0.95)
    assert result.provenance == "SYNTHETIC" and result.promotion == "NO_CANDIDATE"
    assert result.family_rejections + result.family_indeterminate <= result.families
    assert result.unresolved_rate_bounds == (
        result.family_rejections / 2,
        (result.family_rejections + result.family_indeterminate) / 2,
    )


def test_replay_null_family_rejects_resolution_that_forbids_any_rejection() -> None:
    with pytest.raises(ValueError, match="draw resolution"):
        replay_null_study(seed=801, families=2, draws=30, alpha=Decimal("0.05"), confidence=0.95)

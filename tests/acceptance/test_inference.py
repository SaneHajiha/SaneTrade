from random import Random

import pytest

from packages.strategy_core.inference import (
    SharpeEvidence,
    cscv_pbo,
    deflated_sharpe,
    ideal_null_target_probability,
    probabilistic_sharpe,
    sharpe_evidence,
)


def test_synthetic_reference_psr_and_deflation() -> None:
    reference = SharpeEvidence(0, 0, 3, 100)
    assert probabilistic_sharpe(reference, 0, effective_n=100) == 0.5
    large_search = deflated_sharpe(
        reference, effective_n=100, independent_trials=1000, null_sharpe_sd=0.1
    )
    assert large_search.benchmark > 0.3
    assert large_search.probability < 0.01
    assert probabilistic_sharpe(reference, 0, effective_n=101) is None
    assert sharpe_evidence([1, 1, 1]) is None
    assert ideal_null_target_probability(20, 40) == pytest.approx(1 / 3)


def test_synthetic_reversed_in_sample_winners_have_maximal_pbo() -> None:
    x = (1.0, 3.0, 1.0, 3.0, -3.0, -1.0, -3.0, -1.0)
    result = cscv_pbo((x, tuple(-value for value in x)), blocks=4)
    assert result.evaluated_splits == 6 and result.skipped_splits == 0
    assert result.probability == 1


def test_synthetic_thousand_noise_trials_do_not_promote_a_lucky_winner() -> None:
    rng = Random(247)  # noqa: S311 — reproducible hypothesis fixture
    trials = [sharpe_evidence([rng.gauss(0, 1) for _ in range(160)]) for _ in range(1000)]
    estimated = [trial for trial in trials if trial is not None]
    best = max(estimated, key=lambda item: item.sharpe)
    outcome = deflated_sharpe(
        best,
        effective_n=160,
        independent_trials=len(estimated),
        null_sharpe_sd=160**-0.5,
    )
    assert outcome.probability is not None and outcome.probability < 0.95

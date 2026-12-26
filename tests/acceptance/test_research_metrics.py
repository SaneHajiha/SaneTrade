from math import sqrt

import pytest

from packages.strategy_core.research_metrics import measure


def test_synthetic_analytical_metrics() -> None:
    result = measure(
        (1.0, -1.0, 2.0), (100, 110, 99, 121), equity_observations_per_year=3, effective_n_max_lag=0
    )
    assert result.expectancy_r == pytest.approx(2 / 3)
    assert result.profit_factor == 3
    assert result.sqn == pytest.approx(sqrt(3) * (2 / 3) / sqrt(7 / 3))
    assert result.effective_n == 3
    assert result.max_drawdown_fraction == 0.1
    assert result.ulcer_fraction == pytest.approx(sqrt(0.01 / 3))
    assert result.underwater_observations == 1
    assert result.longest_underwater_observations == 1
    assert result.calmar == pytest.approx(2.1)


def test_synthetic_clustered_and_empty_samples() -> None:
    result = measure(
        (1.0,) * 10 + (-1.0,) * 10, (100,), equity_observations_per_year=12, effective_n_max_lag=3
    )
    assert 1 < result.effective_n < 20
    empty = measure((), (100,), equity_observations_per_year=12, effective_n_max_lag=0)
    assert empty.expectancy_r is None
    assert empty.profit_factor is None
    assert empty.sqn is None
    assert empty.effective_n is None
    assert empty.calmar is None
    assert empty.max_drawdown_fraction == 0

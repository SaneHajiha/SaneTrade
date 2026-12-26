"""R-based research statistics with explicit equity frequency and ESS bandwidth."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import fsum, isfinite, sqrt
from statistics import stdev


@dataclass(frozen=True)
class ResearchMetrics:
    trades: int
    expectancy_r: float | None
    profit_factor: float | None
    sqn: float | None
    effective_n: float | None
    max_drawdown_fraction: float
    ulcer_fraction: float
    underwater_observations: int
    longest_underwater_observations: int
    calmar: float | None


def _effective_n(returns: Sequence[float], lag: int, average: float) -> float | None:
    centered = [value - average for value in returns]
    denominator = fsum(value * value for value in centered)
    if not denominator:
        return None
    dependence = fsum(
        (1 - distance / (lag + 1))
        * fsum(left * right for left, right in zip(centered, centered[distance:], strict=False))
        / denominator
        for distance in range(1, lag + 1)
    )
    return max(1.0, len(returns) / max(1.0, 1 + 2 * dependence))


def measure(
    net_returns_r: Sequence[float],
    equity: Sequence[float],
    *,
    equity_observations_per_year: float,
    effective_n_max_lag: int,
) -> ResearchMetrics:
    """Equity includes its starting value and is sampled at a regular interval.

    Underwater duration counts sampled intervals. Effective-N uses a Bartlett-weighted
    estimate of autocorrelation and caps the result at the nominal sample count.
    """
    if (
        not equity
        or not all(isfinite(value) and value > 0 for value in equity)
        or not all(isfinite(value) for value in net_returns_r)
    ):
        raise ValueError("Expected finite R returns and nonempty positive equity")
    if not isfinite(equity_observations_per_year) or equity_observations_per_year <= 0:
        raise ValueError("An explicit positive equity frequency is required")
    count = len(net_returns_r)
    if type(effective_n_max_lag) is not int or not 0 <= effective_n_max_lag < max(count, 1):
        raise ValueError("Effective-N bandwidth is outside the return sample")

    expectancy = fsum(net_returns_r) / count if count else None
    gross_loss = -fsum(value for value in net_returns_r if value < 0)
    profit_factor = (
        fsum(value for value in net_returns_r if value > 0) / gross_loss if gross_loss else None
    )
    deviation = stdev(net_returns_r) if count > 1 else 0
    sqn = sqrt(count) * expectancy / deviation if expectancy is not None and deviation else None
    effective_n = (
        _effective_n(net_returns_r, effective_n_max_lag, expectancy)
        if expectancy is not None
        else None
    )

    peak = equity[0]
    drawdowns = []
    current_underwater = 0
    longest_underwater = 0
    for level in equity[1:]:
        peak = max(peak, level)
        drawdown = (peak - level) / peak
        drawdowns.append(drawdown)
        current_underwater = current_underwater + 1 if drawdown else 0
        longest_underwater = max(longest_underwater, current_underwater)
    max_drawdown = max(drawdowns, default=0.0)
    ulcer = sqrt(fsum(value * value for value in drawdowns) / len(drawdowns)) if drawdowns else 0.0
    calmar = None
    if max_drawdown:
        annualized_return = (equity[-1] / equity[0]) ** (
            equity_observations_per_year / len(drawdowns)
        ) - 1
        calmar = annualized_return / max_drawdown
    return ResearchMetrics(
        count,
        expectancy,
        profit_factor,
        sqn,
        effective_n,
        max_drawdown,
        ulcer,
        sum(value > 0 for value in drawdowns),
        longest_underwater,
        calmar,
    )

"""Pair already computed research outcomes without replacing a missing broker feed."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from packages.data.timebase import utc
from packages.strategy_core.backtest import ExitReason
from packages.strategy_core.research_metrics import ResearchMetrics, measure
from packages.strategy_core.signals import Portfolio

type Broker = Literal["xChief", "Errante"]
type StudyMode = Literal["SHARED_SIGNALS", "INDEPENDENT_STRUCTURES"]


@dataclass(frozen=True)
class Opportunity:
    signal_key: str
    available_at: datetime
    net_r: Decimal | None
    initial_risk_cash: Decimal | None
    status: ExitReason | None = None


@dataclass(frozen=True)
class BrokerStudy:
    broker: Broker
    mode: StudyMode
    portfolio: Portfolio
    start_utc: datetime
    end_utc: datetime
    provenance: Literal["SYNTHETIC", "VERIFIED_REAL", "UNVERIFIED_DST"]
    data_use_approved: bool
    costs_verified: bool
    lot_size: Decimal
    max_positions: int
    cash_currency: str
    opportunities: tuple[Opportunity, ...]
    equity: tuple[float, ...]
    equity_times: tuple[datetime, ...]
    observations_per_year: float


@dataclass(frozen=True)
class TestedPerformance:
    metrics: ResearchMetrics
    win_rate: Decimal
    mean_initial_risk_cash: Decimal


@dataclass(frozen=True)
class BrokerComparison:
    status: Literal[
        "MISSING_FEED", "DATA_NOT_ADMITTED", "COSTS_UNVERIFIED", "NO_SETTLED_OUTCOMES", "READY"
    ]
    mode: StudyMode | None = None
    portfolio: Portfolio | None = None
    provenance: Literal["SYNTHETIC", "VERIFIED_REAL"] | None = None
    shared_opportunities: int | None = None
    xchief_only: int | None = None
    errante_only: int | None = None
    xchief: TestedPerformance | None = None
    errante: TestedPerformance | None = None
    xchief_busy: int | None = None
    errante_busy: int | None = None


def _opportunities(study: BrokerStudy) -> set[tuple[str, datetime]]:
    start, stop = utc(study.start_utc), utc(study.end_utc)
    if start >= stop:
        raise ValueError("Invalid shared UTC interval")
    keys: set[tuple[str, datetime]] = set()
    for row in study.opportunities:
        at = utc(row.available_at)
        key = (row.signal_key, at)
        if not row.signal_key or not start <= at < stop or key in keys:
            raise ValueError("Ambiguous opportunity in the shared interval")
        if row.net_r is not None and (
            not row.net_r.is_finite()
            or row.initial_risk_cash is None
            or not row.initial_risk_cash.is_finite()
            or row.initial_risk_cash <= 0
            or row.status in ("OPEN", "BUSY", "UNFILLED", "AMBIGUOUS")
        ):
            raise ValueError("A settled outcome requires finite returns and witnessed initial risk")
        keys.add(key)
    return keys


def _performance(study: BrokerStudy) -> TestedPerformance | None:
    settled = [
        (row.net_r, row.initial_risk_cash)
        for row in study.opportunities
        if row.net_r is not None and row.initial_risk_cash is not None
    ]
    if not settled:
        return None
    ordered = [float(value) for value, _ in settled]
    return TestedPerformance(
        measure(
            ordered,
            study.equity,
            equity_observations_per_year=study.observations_per_year,
            effective_n_max_lag=0,
        ),
        Decimal(sum(value > 0 for value, _ in settled)) / len(settled),
        sum((risk for _, risk in settled), Decimal(0)) / len(settled),
    )


def compare_studies(xchief: BrokerStudy | None, errante: BrokerStudy | None) -> BrokerComparison:
    if xchief is None or errante is None:
        return BrokerComparison("MISSING_FEED")
    if (xchief.broker, errante.broker) != ("xChief", "Errante"):
        raise ValueError("Expected distinct broker studies")
    if any((s.lot_size, s.max_positions) != (Decimal("0.01"), 1) for s in (xchief, errante)):
        raise ValueError("The study uses one 0.01-lot position per portfolio")
    fields_x = (xchief.mode, xchief.portfolio, utc(xchief.start_utc), utc(xchief.end_utc))
    fields_e = (errante.mode, errante.portfolio, utc(errante.start_utc), utc(errante.end_utc))
    if (
        fields_x != fields_e
        or xchief.observations_per_year != errante.observations_per_year
        or xchief.cash_currency != errante.cash_currency
        or len(xchief.cash_currency) != 3
        or not xchief.cash_currency.isascii()
        or not xchief.cash_currency.isalpha()
        or not xchief.cash_currency.isupper()
    ):
        raise ValueError("Studies require matching scope and equity sampling on a shared interval")
    provenance = xchief.provenance
    if (
        provenance == "UNVERIFIED_DST"
        or provenance != errante.provenance
        or not xchief.data_use_approved
        or not errante.data_use_approved
    ):
        return BrokerComparison("DATA_NOT_ADMITTED")
    left, right = _opportunities(xchief), _opportunities(errante)
    if xchief.mode == "SHARED_SIGNALS" and left != right:
        raise ValueError("Shared signal trials must account for the same opportunities")
    coverage = (
        xchief.mode,
        xchief.portfolio,
        provenance,
        len(left & right),
        len(left - right),
        len(right - left),
    )
    if provenance == "VERIFIED_REAL" and not (xchief.costs_verified and errante.costs_verified):
        return BrokerComparison("COSTS_UNVERIFIED", *coverage)
    x_times = tuple(utc(t) for t in xchief.equity_times)
    e_times = tuple(utc(t) for t in errante.equity_times)
    if (
        len(x_times) < 2
        or x_times != e_times
        or x_times[0] != fields_x[2]
        or x_times[-1] != fields_x[3]
        or len(x_times) != len(xchief.equity)
        or len(e_times) != len(errante.equity)
        or any(
            right - left != x_times[1] - x_times[0] or left >= right
            for left, right in zip(x_times, x_times[1:], strict=False)
        )
    ):
        raise ValueError("Equity observations must cover the same fixed sampling grid")
    x_results, e_results = _performance(xchief), _performance(errante)
    return BrokerComparison(
        "NO_SETTLED_OUTCOMES" if x_results is None or e_results is None else "READY",
        *coverage,
        x_results,
        e_results,
        xchief_busy=sum(row.status == "BUSY" for row in xchief.opportunities),
        errante_busy=sum(row.status == "BUSY" for row in errante.opportunities),
    )

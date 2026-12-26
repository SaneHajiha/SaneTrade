from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.strategy_core.broker_comparison import BrokerStudy, Opportunity, compare_studies

T = datetime(2026, 3, 5, tzinfo=UTC)
A = Opportunity("H4-short", T, Decimal(1), Decimal("0.3"))
B = Opportunity("H1-counter", T + timedelta(hours=1), Decimal(-1), Decimal("0.2"))
X = BrokerStudy(
    "xChief",
    "SHARED_SIGNALS",
    "FIXED",
    T,
    T + timedelta(days=1),
    "SYNTHETIC",
    True,
    False,
    Decimal(".01"),
    1,
    "USD",
    (A, B),
    (100.0, 101.0, 100.0),
    (T, T + timedelta(hours=12), T + timedelta(days=1)),
    730.0,
)
E = replace(
    X,
    broker="Errante",
    opportunities=(replace(A, net_r=Decimal(2)), B),
    equity=(100.0, 102.0, 101.0),
)


def test_distinct_feeds_shared_signals_and_independent_opportunities():
    paired = compare_studies(X, E)
    assert (paired.status, paired.shared_opportunities, paired.xchief_only) == ("READY", 2, 0)
    assert paired.xchief and paired.xchief.metrics.expectancy_r == 0
    assert paired.errante and paired.errante.metrics.expectancy_r == 0.5
    with pytest.raises(ValueError, match="same opportunities"):
        compare_studies(X, replace(E, opportunities=(B,)))
    independent = compare_studies(
        replace(X, mode="INDEPENDENT_STRUCTURES"),
        replace(E, mode="INDEPENDENT_STRUCTURES", opportunities=(B,)),
    )
    assert (
        independent.shared_opportunities,
        independent.xchief_only,
        independent.errante_only,
    ) == (
        1,
        1,
        0,
    )


def test_missing_unverified_and_cost_unverified_inputs_block_actual_results():
    assert compare_studies(X, None).status == "MISSING_FEED"
    assert compare_studies(X, replace(E, broker="Errante", data_use_approved=False)).status == (
        "DATA_NOT_ADMITTED"
    )
    real = compare_studies(
        replace(X, provenance="VERIFIED_REAL"), replace(E, provenance="VERIFIED_REAL")
    )
    assert real.status == "COSTS_UNVERIFIED" and real.errante is None
    with pytest.raises(ValueError, match="0.01-lot"):
        compare_studies(X, replace(E, lot_size=Decimal("0.1")))
    with pytest.raises(ValueError, match="sampling grid"):
        compare_studies(X, replace(E, equity_times=(T, T + timedelta(days=1))))

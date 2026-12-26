from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.data.timebase import EventTimes
from packages.strategy_core.atr import ClosedRange
from packages.strategy_core.backtest import ResearchAccount
from packages.strategy_core.broker_comparison import BrokerStudy, compare_studies
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.owner_portfolios import OwnerReplayFeed, replay_owner_portfolios
from packages.strategy_core.owner_research_signals import ClosedCandle
from packages.strategy_core.signals import Signal

FIRST = datetime(2026, 3, 5, tzinfo=UTC)
T = FIRST + timedelta(hours=60)
SECOND = T + timedelta(minutes=2)
H4 = tuple(
    ClosedCandle(
        "H4",
        FIRST + timedelta(hours=4 * i),
        EventTimes(
            FIRST + timedelta(hours=4 * (i + 1)),
            FIRST + timedelta(hours=4 * (i + 1)),
            FIRST + timedelta(hours=4 * (i + 1)),
        ),
        ClosedRange(Decimal(340500), Decimal(339500), Decimal(340000)),
    )
    for i in range(15)
)
SIGNALS = (
    Signal("one", T, "SHORT", 1, "trend", Decimal(339800), Decimal(340500), Decimal(340000)),
    Signal("two", SECOND, "SHORT", 1, "trend", Decimal(339800), Decimal(340500), Decimal(340000)),
)
QUOTES = (
    ObservedQuote(T, 339800, 339815),
    ObservedQuote(T + timedelta(minutes=1), 339735, 339750),
    ObservedQuote(SECOND, 339800, 339815),
    ObservedQuote(T + timedelta(minutes=3), 340785, 340800),
    ObservedQuote(T + timedelta(minutes=4), 340985, 341000),
)
FEED = OwnerReplayFeed("xChief", "SYNTHETIC", "a" * 64, True, False, H4, QUOTES, ())
ACCOUNT = ResearchAccount(Decimal(".01"), Decimal(1), Decimal(".01"), Decimal(100), Decimal(100))
SCENARIO = Scenario("base", Decimal(1), 0, 0, Decimal(0), Decimal(0), timedelta())


def simulate(feed=FEED, signals=SIGNALS):
    return replay_owner_portfolios(
        feed, signals, scenario=SCENARIO, account=ACCOUNT, smoothing="sma_tr"
    )


def test_single_opportunity_tape_and_independent_occupancy_and_risk():
    actual = simulate()
    fixed, atr_a, atr_b = actual.portfolios
    assert actual == simulate()
    assert tuple(p.variant for p in actual.portfolios) == ("FIXED", "ATR_A", "ATR_B")
    assert [p.busy for p in actual.portfolios] == [0, 1, 1]
    assert [[r.reason for r in p.ledger] for p in actual.portfolios] == [
        ["TARGET", "STOP"],
        ["STOP", "BUSY"],
        ["STOP", "BUSY"],
    ]
    assert [p.ledger[0].exit_at for p in actual.portfolios] == [
        QUOTES[index].available_at for index in (1, 3, 4)
    ]
    assert (atr_a.opportunities[0].initial_risk_cash, atr_b.opportunities[0].initial_risk_cash) == (
        Decimal(10),
        Decimal(12),
    )
    assert all([o.signal_key for o in p.opportunities] == ["one", "two"] for p in actual.portfolios)


def test_causal_prefix_missing_atr_and_admission_are_explicit():
    unavailable = replace(H4[-1], times=EventTimes(T, SECOND, SECOND))
    missing = replace(FEED, h4=H4[:-1] + (unavailable,))
    fixed, atr_a, atr_b = simulate(missing).portfolios
    assert fixed.ledger[0].reason == "TARGET"
    assert atr_a.ledger[0].rejection == atr_b.ledger[0].rejection == "ATR_UNAVAILABLE"
    later = T + timedelta(hours=4)
    future = ClosedCandle(
        "H4",
        T,
        EventTimes(later, later, later),
        ClosedRange(Decimal(350000), Decimal(330000), Decimal(340000)),
    )
    assert simulate(replace(FEED, h4=(*FEED.h4, future))) == simulate()
    prefix = simulate(replace(FEED, quotes=QUOTES[:3]))
    assert [row.ledger[0].reason for row in prefix.portfolios] == ["TARGET", "OPEN", "OPEN"]
    assert [row.busy for row in prefix.portfolios] == [0, 1, 1]
    with pytest.raises(ValueError, match="not admitted"):
        simulate(replace(FEED, provenance="UNVERIFIED_DST"))
    with pytest.raises(ValueError, match="costs"):
        simulate(replace(FEED, provenance="VERIFIED_REAL", costs_verified=False))


def test_comparison_consumes_distinct_quote_tapes_and_preserves_every_opportunity():
    other_feed = replace(
        FEED,
        broker="Errante",
        source_sha256="b" * 64,
        quotes=tuple(ObservedQuote(q.available_at, q.bid_ticks, q.ask_ticks + 2) for q in QUOTES),
    )
    x_results, e_results = simulate(), simulate(other_feed)
    assert x_results.source_sha256 != e_results.source_sha256
    for left, right in zip(x_results.portfolios, e_results.portfolios, strict=True):
        x_study = BrokerStudy(
            "xChief",
            "SHARED_SIGNALS",
            left.variant,
            T,
            T + timedelta(minutes=5),
            "SYNTHETIC",
            True,
            False,
            Decimal(".01"),
            1,
            "USD",
            left.opportunities,
            (100.0, 100.0),
            (T, T + timedelta(minutes=5)),
            105120.0,
        )
        comparison = compare_studies(
            x_study, replace(x_study, broker="Errante", opportunities=right.opportunities)
        )
        assert comparison.shared_opportunities == 2
        assert comparison.xchief_busy == left.busy and comparison.errante_busy == right.busy
        assert left.ledger[0].net_cash != right.ledger[0].net_cash

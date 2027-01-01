"""Synthetic historical-adapter tests. No connection to a broker or database."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.research_rules import ResearchRules
from packages.strategy_core.signals import Signal
from services.api.historical_study import ExecutionWitness, HistoricalStudy, _portfolios
from services.api.history_replay import trace
from services.api.owner_chart import Candle

START = datetime(2026, 3, 5, tzinfo=UTC)
AT = START + timedelta(hours=60)


def test_historical_fixed_stop_r_is_independent_of_capital():
    witness = ExecutionWitness.model_construct(
        utc_offset_minutes=0,
        covered_through=AT + timedelta(minutes=5),
        tick_value_per_lot=D(1),
        rollovers=[],
    )
    signal = Signal("synthetic", AT, "SHORT", 1, "trend", D(339800), D(340500), D(340000))
    bars = [
        Candle(
            time=int(START.timestamp()) + i * 14400,
            open=3400,
            high=3405,
            low=3395,
            close=3400,
        )
        for i in range(15)
    ]
    quotes = (
        ObservedQuote(AT + timedelta(seconds=1), 339800, 339815),
        ObservedQuote(AT + timedelta(seconds=60), 341985, 342000),
    )
    for capital in (1000, 2000):
        params = HistoricalStudy(
            start=START.date(),
            end=AT.date(),
            lots=D("0.01"),
            capital=D(capital),
            spread_ticks=0,
            spread_basis="OBSERVED",
            slippage_ticks=0,
            commission_per_lot_side=D("0"),
            smoothing="sma_tr",
            run_count=5,
            entry_window_seconds=60,
            max_entry_ticks=20,
            fixed_semantics="ABSOLUTE_PRICE_V1",
        )
        book = _portfolios(params, witness, bars, [], [signal], quotes)[0]
        t = book.trades[0]
        assert t.reason == "STOP" and t.net_cash == -22 and t.initial_risk_cash == 22
        assert t.net_r == t.geometry.realized_reward_risk == -1
        assert book.settled_balance == D(capital) - 22
        assert book.final_liquidation_equity == book.settled_balance
        assert book.max_liquidation_drawdown == 22
        for distance in (199, 200):
            limited = params.model_copy(update={"max_bos_ticks": distance})
            result = _portfolios(limited, witness, bars, [], [signal], quotes)[0]
            if distance < 200:
                assert result.trades[0].rejection == "BOS_DISTANCE"
                assert result.final_liquidation_equity is None
            else:
                assert result.trades[0].reason == "STOP"
        fees = params.model_copy(update={"commission_per_lot_side": D(2)})
        t = _portfolios(fees, witness, bars, [], [signal], quotes)[0].trades[0]
        assert t.net_cash == D("-22.04") and t.net_r == D("-22.04") / 22
        interim = ObservedQuote(AT + timedelta(seconds=30), 339285, 339300)
        series = (quotes[0], interim, quotes[1])
        for portfolio in _portfolios(fees, witness, bars, [], [signal], series):
            row = portfolio.trades[0]
            assert row.liquidation.last == row.net_cash
            assert portfolio.final_liquidation_equity == portfolio.settled_balance
            assert portfolio.max_liquidation_drawdown == D("27")
            assert row.net_r == row.net_cash / row.initial_risk_cash
        open_book = _portfolios(fees, witness, bars, [], [signal], series[:2])[0]
        assert open_book.final_liquidation_equity == D(capital) + D("4.96")
        assert open_book.max_liquidation_drawdown == D("0.19")
        assert open_book.trades[0].net_cash is None


def test_spread_uses_only_last_observable_quote_before_close():
    from services.api.historical_study import _decision_spreads

    bars = bars_with_extra_tick()
    cutoff = AT - timedelta(minutes=120)
    observations = (
        ObservedQuote(cutoff - timedelta(seconds=61), 10000, 10020),
        ObservedQuote(cutoff - timedelta(seconds=1), 10000, 10011),
        ObservedQuote(cutoff, 10000, 10100),
    )
    assert _decision_spreads(bars, observations[:1], 120) == {}
    spreads = _decision_spreads(bars, observations, 120)
    assert spreads == {int(AT.timestamp()): 11}
    rules = ResearchRules.model_validate_json(
        rules_for_atr().model_dump_json().replace("atr_ticks", "spread_ticks").replace("200", "10")
    )
    steps, _, _ = trace(bars, "H4", rules, 5, decision_spreads=spreads)
    assert steps[14].entry_check.outcome == "MATCH"
    assert steps[15].entry_check.outcome == "MISSING"


def bars_with_extra_tick():
    return [
        Candle(
            time=int(START.timestamp()) + i * 14400,
            open=100,
            high=101.01 if i == 12 else 101,
            low=99,
            close=100,
        )
        for i in range(21)
    ]


def rules_for_atr(lag=0):
    group = dict(
        combine="all",
        conditions=[dict(kind="numeric", metric="atr_ticks", op="gt", ticks=200, lag=lag)],
    )
    return ResearchRules.model_validate(dict(schema_version=1, entry=group, exit=group))


def test_fractional_atr_preserves_threshold_lag_and_causal_prefix():
    bars = bars_with_extra_tick()
    steps, _, _ = trace(bars, "H4", rules_for_atr(), 5)
    assert all(s.entry_check.outcome == "MISSING" for s in steps[:14])
    assert all(s.entry_check.outcome == "MATCH" for s in steps[14:])
    assert trace(bars[:17], "H4", rules_for_atr(), 5)[0] == steps[:16]
    lagged, _, _ = trace(bars, "H4", rules_for_atr(1), 5)
    assert lagged[14].entry_check.outcome == "MISSING"
    assert lagged[15].entry_check.outcome == "MATCH"


def test_wilder_and_sma_diverge_when_large_range_leaves_seed():
    bars = bars_with_extra_tick()
    bars[12] = bars[12].model_copy(update={"high": 101.0})
    bars[1] = bars[1].model_copy(update={"high": 101.14})
    simple, _, _ = trace(bars, "H4", rules_for_atr(), 5, smoothing="sma_tr")
    wilder, _, _ = trace(bars, "H4", rules_for_atr(), 5, smoothing="wilder")
    assert simple[14].entry_check.outcome == wilder[14].entry_check.outcome == "MATCH"
    assert simple[15].entry_check.outcome == "NO_MATCH"
    assert wilder[15].entry_check.outcome == "MATCH"


def test_gap_resets_atr_without_carrying_values_forward():
    bars = bars_with_extra_tick()
    steps, gaps, _ = trace(bars[:16] + bars[17:], "H4", rules_for_atr(), 5, smoothing="wilder")
    assert gaps == 1
    assert steps[14].entry_check.outcome == "MATCH"
    assert all(s.entry_check.outcome == "MISSING" for s in steps[15:])


def test_historical_reader_does_not_upgrade_unversioned_results(tmp_path):
    import hashlib
    import json
    from uuid import UUID

    from services.api.historical_study import HistoricalReport, historical_study

    day = tmp_path / "xchief-h4-native/XAUUSD.p/H4/2026-03-05"
    day.mkdir(parents=True)
    data = json.dumps(
        {
            "provenance": "XCHIEF_NATIVE_H4",
            "symbol": "XAUUSD.p",
            "time_basis": "UNVERIFIED_DST",
            "input_sha256": ["b" * 64],
            "quality": "BROKER_H4_UNVERIFIED_DST",
            "candles": [bar.model_dump() for bar in bars_with_extra_tick()[:3]],
        }
    ).encode()
    (day / (hashlib.sha256(data).hexdigest() + ".json")).write_bytes(data)
    params = HistoricalStudy(
        start=START.date(),
        end=AT.date(),
        lots=D("0.01"),
        capital=D(1000),
        spread_ticks=0,
        spread_basis="OBSERVED",
        slippage_ticks=0,
        commission_per_lot_side=D("0"),
        smoothing="wilder",
        run_count=5,
        entry_window_seconds=60,
        max_entry_ticks=20,
        fixed_semantics="ABSOLUTE_PRICE_V1",
    )
    report = historical_study(tmp_path, UUID(int=1), rules_for_atr(), params)
    assert report.metrics_version == "INITIAL_STOP_R_DECIMAL_ATR_V2"
    assert HistoricalReport.model_validate_json(report.model_dump_json()) == report
    previous = report.model_dump_json(exclude={"metrics_version"})
    assert HistoricalReport.model_validate_json(previous).metrics_version is None

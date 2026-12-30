from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial

from packages.data.timebase import EventTimes
from packages.strategy_core.backtest import ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.events import BarClosed
from packages.strategy_core.replay_benchmarks import (
    BASELINES,
    baseline_tapes,
    empirical_upper_tail,
    extended_tapes,
    holm_family,
    matched_entry_null,
    summarize,
)


def test_causal_baselines_and_matched_null_share_identical_replay_and_cost():
    start = datetime(2026, 11, 12, 10, tzinfo=UTC)
    bars = []
    quotes = []
    for i, price in enumerate((10000, 10010, 9990, 10040, 10075, 10050, 9960, 9900, 9930, 9990)):
        at = start + timedelta(minutes=i)
        bars.append(
            BarClosed(
                EventTimes(at, at, at),
                at - timedelta(minutes=1),
                price,
                price + 4,
                price - 4,
                price,
            )
        )
        quotes.append(ObservedQuote(at, price, price + 1))
    tape = tuple(bars)
    baseline = baseline_tapes(tape, lookback=2)
    assert set(baseline) == set(BASELINES) and all(baseline.values())
    truncated = baseline_tapes(tape[:-1], lookback=2)
    for name in BASELINES:
        assert (
            tuple(s for s in baseline[name] if s.available_at < bars[-1].times.available_at)
            == truncated[name]
        )
    extensions = extended_tapes(tape, (), lookback=4)
    shorter = extended_tapes(tape[:-1], (), lookback=4)
    assert extensions["mtf_structure"] == ()
    for name in extensions:
        assert (
            tuple(s for s in extensions[name] if s.available_at < bars[-1].times.available_at)
            == shorter[name]
        )
    common = partial(
        tick_backtest,
        quotes=quotes,
        scenario=Scenario("base", Decimal(1), 1, 1, Decimal(3), Decimal(3), timedelta(0)),
        account=ResearchAccount(
            Decimal(".01"), Decimal(1), Decimal(".01"), Decimal(1000), Decimal(20)
        ),
        pip_size=Decimal(".01"),
        entry_atr_ticks={},
        atr_reward_multiple=None,
        rollovers=(),
    )
    candidate = baseline["range_break"]
    observed = summarize(common(candidate), len(candidate))
    draws = matched_entry_null(tape, candidate, common, lookback=2, seed=100, repetitions=30)
    assert draws == matched_entry_null(
        tape, candidate, common, lookback=2, seed=100, repetitions=30
    )
    assert {item.attempted_entries for item in draws} == {len(candidate)}
    assert len({(row.net_r, row.settled) for row in draws}) > 1
    assert all(
        trade.commission_cash == Decimal(".06")
        for trade in common(candidate)
        if trade.net_cash is not None
    )
    value = empirical_upper_tail(observed, draws)
    assert value is None or Decimal(1) / 31 <= value <= 1
    assert holm_family(
        {"momentum": Decimal(".01"), "range_break": Decimal(".02"), "mean_reversion": None}
    ) == {
        "momentum": Decimal(".03"),
        "range_break": Decimal(".04"),
        "mean_reversion": None,
    }

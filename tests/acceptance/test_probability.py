from datetime import UTC, datetime, timedelta

from packages.strategy_core.backtest import ReplayTrade
from packages.strategy_core.probability import calibration, historical_frequency, outcome_label


def test_label_does_not_expose_future_and_abstains_when_coverage_is_missing():
    decision = datetime(2026, 3, 1, tzinfo=UTC)
    entry = decision + timedelta(minutes=1)
    exit_time = entry + timedelta(minutes=1)
    horizon = decision + timedelta(minutes=4)
    trade = ReplayTrade("synthetic", "FIXED", "TARGET", entry, exit_time)
    options = dict(decided_at=decision, horizon=horizon, coverage_through=horizon)
    assert outcome_label(trade, as_of=entry, **options) is None
    observed = outcome_label(trade, as_of=exit_time, **options)
    assert observed and (observed.outcome, observed.available_at) == ("TP_FIRST", exit_time)
    for reason, expected in (("STOP", "SL_FIRST"), ("OTHER_EXIT", "OTHER_EXIT")):
        closed = ReplayTrade("synthetic", "FIXED", reason, entry, exit_time)
        label = outcome_label(closed, as_of=exit_time, **options)
        assert label and label.outcome == expected
    assert (
        historical_frequency([observed], target="TP_FIRST", as_of=entry, minimum=1, level=0.95)
        is None
    )
    timed = outcome_label(ReplayTrade("synthetic", "ATR", "OPEN", entry), as_of=horizon, **options)
    assert timed and timed.outcome == "TIMEOUT"
    unfilled = outcome_label(ReplayTrade("synthetic", "ATR", "UNFILLED"), as_of=horizon, **options)
    assert unfilled and not unfilled.filled
    uncertain = ReplayTrade("synthetic", "FIXED", "AMBIGUOUS", entry, exit_time)
    assert outcome_label(uncertain, as_of=horizon, **options) is None


def test_known_synthetic_frequencies_are_calibrated_with_frozen_baseline():
    pairs = [(0.2, i < 20) for i in range(100)] + [(0.8, i < 80) for i in range(100)]
    result = calibration(pairs, training_base_rate=0.5, bins=5, minimum=100)
    assert result and result.reliability == ((100, 0.2, 0.2), (100, 0.8, 0.8))
    assert result.brier < result.baseline_brier and result.log_loss < result.baseline_log_loss
    assert calibration(pairs[:10], training_base_rate=0.5, bins=5, minimum=100) is None

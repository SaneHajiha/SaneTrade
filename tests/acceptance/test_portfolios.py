from decimal import Decimal

import pytest

from packages.strategy_core.backtest import ReplayTrade
from packages.strategy_core.portfolios import compare


def test_synthetic_netting_keeps_second_book_shadow() -> None:
    results = (
        ReplayTrade("one", "FIXED", "STOP", net_r=Decimal(-1)),
        ReplayTrade("one", "ATR", "TARGET", net_r=Decimal(2)),
        ReplayTrade("two", "FIXED", "TARGET", net_r=Decimal(3)),
        ReplayTrade("two", "ATR", "STOP", net_r=Decimal(-2)),
        ReplayTrade("three", "ATR", "BUSY"),
    )
    netting = compare(results, mode="netting", primary="FIXED")
    assert netting.fixed.status == "RESEARCH" and netting.atr.status == "SHADOW"
    assert netting.fixed.signal_count == 2 and netting.atr.signal_count == 3
    assert netting.paired_signals == 2
    assert netting.paired_outcome_correlation == pytest.approx(-1)
    assert compare(results, mode="hedging", primary="FIXED").atr.status == "RESEARCH"

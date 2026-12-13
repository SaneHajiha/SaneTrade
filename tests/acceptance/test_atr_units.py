from decimal import Decimal

import pytest

from packages.strategy_core.atr import ClosedRange, atr_series, pips_to_price, price_to_pips


def test_atr_uses_previous_close_for_a_gap_and_an_explicit_warmup():
    bars = [
        ClosedRange(Decimal(hi), Decimal(lo), Decimal(cl))
        for hi, lo, cl in [(10, 8, 9), (13, 11, 12), (12, 10, 11), (13, 12, 12)]
    ]
    assert atr_series(bars, period=2) == [None, None, Decimal(3), Decimal(2)]
    assert atr_series(bars, period=2, smoothing="wilder") == [
        None,
        None,
        Decimal(3),
        Decimal("2.5"),
    ]
    assert atr_series(bars, period=1) == [None, Decimal(4), Decimal(2), Decimal(2)]
    assert atr_series([], period=2) == []


def test_reject_invalid_ohlc_and_period():
    with pytest.raises(ValueError):
        ClosedRange(Decimal(11), Decimal(10), Decimal(12))
    with pytest.raises(ValueError):
        atr_series([], period=0)


@pytest.mark.parametrize("scale", ["0.01", "0.1", "1.0"])
def test_candidate_pip_sizes_round_trip_without_rounding(scale):
    pip_size = Decimal(scale)
    movement = pips_to_price(Decimal("40"), pip_size=pip_size)
    assert price_to_pips(movement, pip_size=pip_size) == Decimal("40")
    with pytest.raises(ValueError):
        pips_to_price(Decimal("40"), pip_size=Decimal("NaN"))

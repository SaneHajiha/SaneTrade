from decimal import Decimal as D

from packages.strategy_core.owner_policy import check_contract, entry_relative_examples


def test_owner_examples_and_observed_contract_preserve_independent_units():
    assert entry_relative_examples(D("3400"), "LONG") == (D("3399.80"), D("3400.40"))
    assert entry_relative_examples(D("3400"), "SHORT") == (D("3400.20"), D("3399.60"))
    check = check_contract(
        point=D(".01"),
        tick_size=D(".01"),
        spread_points=15,
        stops_points=0,
        freeze_points=0,
        lot_min=D(".01"),
        lot_max=D("100"),
        lot_step=D(".01"),
    )
    assert check.stop_on_grid and check.target_on_grid and check.volume_on_grid
    assert check.spread_to_stop == D(".75") and check.ticks_after_stop_and_spread == 5
    assert not check.stop_inside_minimum and not check.stop_inside_freeze_distance

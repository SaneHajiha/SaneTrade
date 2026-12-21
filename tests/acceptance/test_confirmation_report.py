from decimal import Decimal

import pytest

from tools.confirmation_report import report


def test_synthetic_confirmation_window_boundaries_and_variable_mass():
    data = report()
    assert data["rows"] == 576 and len(data["cells"]) == 24
    assert data["weighted_expiry"] == {30: Decimal(".5"), 120: Decimal(".25"), 600: 0}
    assert report((0, 0, 0, 1))["weighted_expiry"] == {30: 1, 120: 1, 600: 0}
    for cell in data["cells"]:
        assert sum(cell["outcomes"].values()) == cell["attempts"] == 24
        if cell["delay_s"] > cell["ttl_s"]:
            assert cell["outcomes"] == {"ENTRY_EXPIRED": 24}
            assert cell["conditional_net_r"] is None
        else:
            assert not cell["outcomes"]["ENTRY_EXPIRED"]
    for bad in ((0, 0, 0, 0), (1, 2, -1, 0), (1, 3), (True, 1, 1, 1)):
        with pytest.raises(ValueError):
            report(bad)

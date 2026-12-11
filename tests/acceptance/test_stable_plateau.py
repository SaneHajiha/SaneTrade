from packages.strategy_core.optimizer import GridCheckpoint, stable_plateau


def test_synthetic_plateau_picks_stable_middle_and_rejects_spike():
    rows = tuple(
        ((("index", float(i)),), value)
        for i, value in enumerate((0.0, 9.0, 0.1, 4.0, 4.1, 4.0, 0.2))
    )
    assert stable_plateau(
        GridCheckpoint("synthetic", rows), allowed_drop=0.25, minimum_neighbours=2
    ) == (("index", 4.0),)
    assert (
        stable_plateau(
            GridCheckpoint("synthetic", rows[:3]), allowed_drop=0.25, minimum_neighbours=2
        )
        is None
    )

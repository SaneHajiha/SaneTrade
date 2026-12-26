from packages.strategy_core.optimizer import GridCheckpoint, sensitivity_map, stable_plateau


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
    points = sensitivity_map(
        GridCheckpoint("synthetic", rows), allowed_drop=0.25, minimum_neighbours=2
    )
    assert points[1].score == 9.0 and not points[1].stable
    assert points[4].neighbourhood_floor == 4.0 and points[4].stable


def test_missing_adjacent_candidate_cannot_be_stable():
    rows = tuple(
        ((("x", float(x)), ("y", float(y))), 1.0)
        for x in range(3)
        for y in range(3)
        if (x, y) != (1, 0)
    )
    points = sensitivity_map(
        GridCheckpoint("synthetic-missing", rows), allowed_drop=0, minimum_neighbours=2
    )
    middle = next(point for point in points if dict(point.parameters) == {"x": 1, "y": 1})
    assert (middle.observed_neighbours, middle.expected_neighbours, middle.stable) == (3, 4, False)

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.strategy_core.geometry import Box, Geometry, PriorRange, Wait, build_box
from packages.strategy_core.runs import RunConfirmed

FIRST = datetime(2026, 3, 16, tzinfo=UTC)
RUN = RunConfirmed("DOWN", FIRST + timedelta(days=1), 35, 7, 2, 8, FIRST, 60, 35, 58, 36)


def test_synthetic_geometry_uses_only_available_anchors() -> None:
    previous = replace(
        RUN, direction="UP", available_at=FIRST - timedelta(hours=4), boundary_ticks=71
    )
    span = PriorRange(FIRST - timedelta(hours=1), 67, 32)

    def build(geometry: Geometry, opposite: RunConfirmed | None = previous) -> Box | Wait:
        return build_box(
            RUN,
            geometry,
            last_opposite=opposite,
            pre_run_range=span,
            atr_ticks=None,
            min_height_atr=None,
            max_height_atr=None,
        )

    assert build("G1") == Box(35, 60, Decimal("47.5"), "G1", RUN.available_at)
    assert build("G2") == Box(35, 71, Decimal(53), "G2", RUN.available_at)
    assert build("G2b") == Box(35, 67, Decimal(51), "G2b", RUN.available_at)
    assert build("G3") == Box(35, 58, Decimal("46.5"), "G3", RUN.available_at)
    assert build("G2", None) == Wait("ANCHOR_UNAVAILABLE")
    assert build("G2", replace(previous, available_at=FIRST)) == Wait("ANCHOR_UNAVAILABLE")


def test_synthetic_geometry_bounds_and_atr_filter() -> None:
    assert build_box(
        RUN,
        "G1",
        last_opposite=None,
        pre_run_range=None,
        atr_ticks=Decimal("10"),
        min_height_atr=None,
        max_height_atr=Decimal(2),
    ) == Wait("HEIGHT_FILTER")
    assert build_box(
        RUN,
        "G1",
        last_opposite=None,
        pre_run_range=None,
        atr_ticks=None,
        min_height_atr=Decimal(1),
        max_height_atr=None,
    ) == Wait("INVALID_ATR")
    assert build_box(
        replace(RUN, boundary_ticks=60),
        "G1",
        last_opposite=None,
        pre_run_range=None,
        atr_ticks=None,
        min_height_atr=None,
        max_height_atr=None,
    ) == Wait("INVALID_BOUNDS")

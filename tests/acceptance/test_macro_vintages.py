from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.data.macro_vintages import MacroFamily, MacroVintage, ValueUnit, initial_vintages


def test_synthetic_calendar_cot_dxy_yields_never_backfill_initial_releases():
    released = datetime(2026, 11, 12, 12, tzinfo=UTC)
    received = released + timedelta(seconds=3)
    families: tuple[tuple[MacroFamily, ValueUnit], ...] = (
        ("CALENDAR", "calendar_marker"),
        ("COT", "contracts"),
        ("DXY", "index"),
        ("YIELDS", "percent"),
    )
    fixture = tuple(
        MacroVintage(
            family,
            "SYNTHETIC_SERIES",
            "SYNTHETIC_PERIOD",
            0,
            released,
            received,
            Decimal(i),
            unit,
            "fixture",
            "project-generated test data",
            "SYNTHETIC",
        )
        for i, (family, unit) in enumerate(families)
    )
    revision = replace(
        fixture[1], revision=1, value=Decimal(99), received_at=received + timedelta(days=1)
    )
    assert initial_vintages(fixture, as_of=released) == ()
    assert initial_vintages([revision], as_of=received + timedelta(days=2)) == ()
    assert set(initial_vintages([revision, *fixture], as_of=received + timedelta(days=2))) == set(
        fixture
    )
    assert set(initial_vintages([*fixture, fixture[0]], as_of=received)) == set(fixture)
    with pytest.raises(ValueError, match="Conflicting"):
        initial_vintages([*fixture, replace(fixture[0], value=Decimal(10))], as_of=received)
    with pytest.raises(ValueError, match="Invalid"):
        replace(fixture[0], received_at=released - timedelta(seconds=1))

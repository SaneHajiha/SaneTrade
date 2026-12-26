from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.strategy_core.risk import Candidate, Contract, Limits, RiskState, assess

NOW = datetime(2026, 3, 16, tzinfo=UTC)
CONTRACT = Contract(Decimal("0.1"), Decimal("0.01"), Decimal(100), Decimal("0.01"), Decimal(100))
LIMITS = Limits(
    timedelta(seconds=2),
    timedelta(seconds=1),
    Decimal("0.2"),
    Decimal(1),
    Decimal("0.005"),
    Decimal(2),
    Decimal("0.03"),
    Decimal("0.02"),
)
STATE = RiskState(
    NOW,
    NOW,
    timedelta(),
    True,
    True,
    Decimal(10_000),
    Decimal(1000),
    Decimal(0),
    Decimal(0),
    Decimal(0),
    False,
)
CANDIDATE = Candidate(
    "LONG",
    Decimal(100),
    Decimal("98.91"),
    Decimal("103.09"),
    Decimal("0.1"),
    Decimal(1),
    Decimal(100),
)


@pytest.mark.parametrize(
    ("state", "reason"),
    (
        (replace(STATE, connected=None), "UNKNOWN_OR_UNAVAILABLE"),
        (replace(STATE, session_open=False), "UNKNOWN_OR_UNAVAILABLE"),
        (replace(STATE, cooldown=True), "UNKNOWN_OR_UNAVAILABLE"),
        (replace(STATE, quote_at=NOW - timedelta(seconds=3)), "STALE_QUOTE"),
        (replace(STATE, clock_offset=timedelta(seconds=2)), "CLOCK_SKEW"),
        (replace(STATE, weekly_loss_fraction=Decimal("0.02")), "LOSS_LIMIT"),
        (replace(STATE, daily_loss_fraction=Decimal("0.03")), "LOSS_LIMIT"),
        (replace(STATE, free_margin=Decimal(0)), "MARGIN"),
        (replace(STATE, existing_lots=Decimal(2)), "VOLUME_OR_EXPOSURE"),
    ),
)
def test_synthetic_risk_rejects_each_condition(state, reason) -> None:
    decision = assess(CANDIDATE, state, CONTRACT, LIMITS)
    assert not decision.allowed and decision.reason == reason


def test_synthetic_risk_rechecks_grid_and_economics() -> None:
    allowed = assess(CANDIDATE, STATE, CONTRACT, LIMITS)
    assert allowed.allowed
    assert allowed.stop == Decimal(99) and allowed.target == Decimal(103)
    assert allowed.lots == Decimal("0.49")
    assert assess(replace(CANDIDATE, spread=Decimal("0.25")), STATE, CONTRACT, LIMITS).reason == (
        "INVALID_BOUNDS_OR_SPREAD"
    )
    assert (
        assess(replace(CANDIDATE, target=Decimal("100.7")), STATE, CONTRACT, LIMITS).reason
        == "NET_RR"
    )


def test_unverified_calendar_cannot_authorize_even_numeric_loss_controls() -> None:
    from packages.strategy_core.loss_windows import Equity, LossWindows, losses

    point = Equity(NOW, Decimal(10000))
    utc_control = losses(current=point, opening_equity=(point,), provenance="UNVERIFIED_DST")
    assert utc_control.daily == utc_control.weekly == 0
    for invalid in (
        utc_control,
        replace(utc_control, provenance="VERIFIED_REAL"),
        LossWindows(Decimal(0), Decimal(0), "SYNTHETIC", "CLOSED_SESSION"),
    ):
        decision = assess(CANDIDATE, STATE.with_loss_windows(invalid), CONTRACT, LIMITS)
        assert not decision.allowed and decision.reason == "UNKNOWN_OR_UNAVAILABLE"
    assert assess(
        CANDIDATE,
        STATE.with_loss_windows(replace(utc_control, provenance="SYNTHETIC")),
        CONTRACT,
        LIMITS,
    ).allowed

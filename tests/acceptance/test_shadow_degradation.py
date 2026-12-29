"""Synthetic CX-124 evidence. No activation or promotion adapter."""

from datetime import UTC, datetime, timedelta

import pytest

from packages.strategy_core.shadow_degradation import ShadowPolicy, ShadowReturn, shadow_degradation


def test_planted_degradation_alert_is_causal_and_does_not_promote():
    policy = ShadowPolicy("frozen", "shadow", 0.0, 0.002, 0.025, 4, 0.0, 4.0, 0.1)
    start = datetime(2026, 11, 12, tzinfo=UTC)
    rows = [
        ShadowReturn(start + timedelta(days=index), champion, challenger)
        for index, (champion, challenger) in enumerate(
            [(0.012, 0.008), (0.009, 0.004), (0.010, 0.013), (-0.03, 0.007), (-0.05, 0.01)]
        )
    ]
    full = shadow_degradation(rows, policy)
    assert not any(row.alert for row in full[:3])
    assert full[2].champion_psr is None
    assert full[3].alert and full[3].champion_psr is not None
    assert full[3].challenger_psr is not None
    assert [(row.champion_version, row.challenger_version) for row in full] == [
        ("frozen", "shadow")
    ] * len(rows)
    assert shadow_degradation(rows[:-1], policy) == full[:-1]
    with pytest.raises(ValueError, match="strictly increasing"):
        shadow_degradation([rows[0], rows[0]], policy)

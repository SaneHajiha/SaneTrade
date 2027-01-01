"""SYNTHETIC checkpoint guards. These fixtures never enter the historical archive."""

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from services.api import historical_grid as grid
from services.api.historical_study import HistoricalReport


def _report(
    source: str = "a", *, status: str = "NO_SETUP", clock: str = "REVIEWED_UTC"
) -> HistoricalReport:
    return cast(
        HistoricalReport,
        SimpleNamespace(
            diagnostics=SimpleNamespace(result=status),
            execution="M1_CHECKED_BID_ASK",
            costs="HYPOTHETICAL",
            parameters=SimpleNamespace(gap_policy="ignore", smoothing="wilder"),
            source_hashes=[source * 64],
            source_sha256="b" * 64,
            clock=clock,
            portfolios=[
                SimpleNamespace(
                    variant=v,
                    settled=0,
                    net_profit=None,
                    total_cost=None,
                    max_liquidation_drawdown=None,
                    trades=[],
                )
                for v in ("FIXED", "ATR_A", "ATR_B")
            ],
        ),
    )


def test_history_grid_refuses_clock_warmup_and_snapshot_drift() -> None:
    first = grid.observe(_report(), [])
    for report in (
        _report("d"),
        _report(clock="UNVERIFIED_DST"),
        _report(status="INSUFFICIENT_WARMUP"),
        _report(status="STRUCTURAL_ONLY"),
    ):
        with pytest.raises(ValueError):
            grid.observe(report, [first])


def test_optuna_prefix_and_isolated_transfer(monkeypatch: pytest.MonkeyPatch) -> None:
    first = grid.observe(_report(), [])
    first.observations[0].net = Decimal(25)
    first.observations[0].drawdown = Decimal(2)
    first.observations[0].settled = 1
    first.observations[0].open_trades = 1

    def probe(payload: dict[str, object]) -> bytes:
        assert first.source not in str(payload)
        assert first.replay not in str(payload)
        for book in ("FIXED", "ATR_A", "ATR_B"):
            assert json.loads(json.dumps(payload))["history"][0]["objectives"][book] is None
        return json.dumps(
            {
                "choices": [
                    {"smoothing": s, "gap_policy": g}
                    for s in ("wilder", "sma_tr")
                    for g in ("ignore", "require_body_cross")
                ],
                "fronts": {"FIXED": [], "ATR_A": [], "ATR_B": []},
            }
        ).encode()

    monkeypatch.setattr(grid.optuna_pilot, "pilot_section", probe)
    assert grid.plan(47, [first]).fronts["FIXED"] == []
    with pytest.raises(ValueError, match="prefix"):
        grid.plan(47, [first, first])


def test_isolated_sampler_resumes_same_grid_without_inventing_scores() -> None:
    if grid.optuna_pilot.runtime() is None:
        pytest.skip("Optional locked Optuna runtime required")
    choices = grid.plan(47, []).choices
    rows = []
    for choice in choices:
        row = grid.observe(_report(), rows)
        rows.append(row.model_copy(update=choice.model_dump()))
    empty = grid.plan(47, rows)
    assert empty.choices == choices
    assert empty.fronts == {"FIXED": [], "ATR_A": [], "ATR_B": []}
    for i, row in enumerate(rows):
        fixed = row.observations[0]
        fixed.settled = 1
        fixed.net = Decimal(i)
        fixed.drawdown = Decimal(3 - i)
    assert grid.plan(47, rows).fronts == {"FIXED": [3], "ATR_A": [], "ATR_B": []}

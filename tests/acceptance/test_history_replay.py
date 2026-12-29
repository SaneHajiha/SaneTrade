"""Synthetic snapshots only. No account data or network access."""

from datetime import date
from uuid import UUID

import pytest
from pydantic import ValidationError

from packages.strategy_core.research_rules import ResearchRules
from services.api.history_replay import HistoryRequest, history, price, trace
from services.api.owner_chart import Candle
from tools.export_research_charts import export

KEY = UUID(int=7)
DAY = 1773619200
BODY = HistoryRequest(
    dataset="xchief-h4-native", start=date(2026, 3, 16), days=1, preset="A_G1_RESEARCH", run_count=2
)


def scenario(folder, *, metric="close_ticks", gap=False, last=9):
    source = folder / "stub"
    source.write_bytes(b"SYNTHETIC")
    rows = [
        (DAY + i * 14400, 9, 13, 7, last if i == 5 else 10) for i in range(6) if i != 2 or not gap
    ]
    export(folder, BODY.dataset, [source], rows)

    def group(lag):
        return dict(
            combine="all",
            conditions=[dict(kind="numeric", metric=metric, op="gt", ticks=800, lag=lag)],
        )

    return ResearchRules.model_validate(dict(schema_version=1, entry=group(1), exit=group(0)))


def test_synthetic_prefix_and_unseen_prices(tmp_path):
    rules = scenario(tmp_path)
    full = history(tmp_path, KEY, rules, BODY)
    assert [s.action for s in full.steps] == ["MISSING", "ENTER", "EXIT", "ENTER", "EXIT"]
    assert full == history(tmp_path, KEY, rules, BODY)
    assert full.data_status == "UNVERIFIED_DST" and len(full.source_hashes) == 1
    short = BODY.model_copy(update={"through_label": DAY + 14400 * 2})
    assert history(tmp_path, KEY, rules, short).steps == full.steps[:2]
    other = tmp_path / "other"
    other.mkdir()
    altered = history(other, KEY, scenario(other, last=12), BODY)
    assert full.steps == altered.steps
    assert full.trace_sha256 != altered.trace_sha256


def test_synthetic_gap_resets_lag_and_never_invents_spread(tmp_path):
    trace = history(tmp_path, KEY, scenario(tmp_path, gap=True), BODY)
    assert trace.gap_reset_count == 1
    assert [s.action for s in trace.steps] == ["MISSING", "MISSING", "ENTER"]
    other = tmp_path / "other"
    other.mkdir()
    trace = history(other, KEY, scenario(other, metric="spread_ticks"), BODY)
    assert all(s.action == "MISSING" for s in trace.steps)
    with pytest.raises(ValidationError):
        HistoryRequest.model_validate({**BODY.model_dump(), "dataset": "../other"})


def test_synthetic_bad_grid_and_corruption(tmp_path):
    rules = scenario(tmp_path, last=9.005)
    with pytest.raises(ValueError, match="Off-grid"):
        price(9.005)
    file = next(tmp_path.rglob("*.json"))
    file.write_bytes(file.read_bytes() + b" ")
    with pytest.raises(ValueError, match="identity"):
        history(tmp_path, KEY, rules, BODY)


def test_g2b_fallback_uses_only_the_contiguous_prefix_before_the_run(tmp_path):
    rules = scenario(tmp_path)
    rows = [
        (15, 20, 6, 15),  # pre-run anchor
        (14, 21, 9, 10),
        (11, 30, 7, 8),  # wider wick during the run cannot anchor the box
        (7.5, 9, 5, 6),  # strict BOS
        (6, 22, 5, 6),
    ]
    series = [
        Candle(time=DAY + index * 14400, open=o, high=h, low=low, close=c)
        for index, (o, h, low, c) in enumerate(rows)
    ]
    fallback, _, _ = trace(series, "H4", rules, 2, geometry="G2b", trace_box_wait=True)
    strict, _, _ = trace(series, "H4", rules, 2, geometry="G2", trace_box_wait=True)
    assert "BOX_WAIT_ANCHOR_UNAVAILABLE" in strict[2].events
    assert "BOS" in fallback[3].events
    assert fallback[3].upper_ticks == 2000
    prefix, _, _ = trace(series[:-1], "H4", rules, 2, geometry="G2b")
    assert prefix == fallback[:3]

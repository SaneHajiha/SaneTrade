from services.api.blind_review import build_review_cuts
from tools.export_research_charts import export

DAY = 1773619200


def _snapshot(folder, last):
    source = folder / "source"
    source.write_bytes(b"SYNTHETIC")
    rows = [(DAY + i * 14400, 9, 13, 7, last if i == 5 else 10) for i in range(6)]
    export(folder, "xchief-h4-native", [source], rows)
    cuts = build_review_cuts(folder, 1)
    assert len(cuts) == 1
    return cuts[0]


def test_following_bar_prices_do_not_enter_a_blind_cut(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    first, revised = _snapshot(a, 9), _snapshot(b, 12)
    assert first.candles == revised.candles
    assert first.cut_sha256 != revised.cut_sha256
    assert first.time_basis == "UNVERIFIED_DST"
    assert first.decision_label == first.candles[-1].time + 14400
    assert len(first.candles) == 5
    assert "events" not in first.model_dump() and "action" not in first.model_dump()

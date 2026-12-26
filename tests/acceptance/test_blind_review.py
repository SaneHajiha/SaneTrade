import json

from services.api.blind_review import build_review_cuts
from tools.export_research_charts import export

DAY = 1773619200


def _snapshot(folder, last):
    source = folder / "source"
    source.write_bytes(b"SYNTHETIC")
    rows = [(DAY + i * 14400, 9, 13, 7, last if i == 4 else 10) for i in range(5)]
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
    assert len(first.candles) == 4
    assert first.h1_status == "INCOMPLETE" and first.h1_candles == ()
    assert "events" not in first.model_dump() and "action" not in first.model_dump()


def test_paired_hours_require_complete_minutes_matching_native_h4(tmp_path):
    source = tmp_path / "source.json"
    h4 = [(DAY + i * 14400, 9, 13, 7, 10) for i in range(6)]
    m1 = [(DAY + i * 60, 9, 13, 7, 10) for i in range(6 * 240)]
    source.write_text(json.dumps({"h4": h4, "m1": m1}), encoding="utf-8")
    export(tmp_path, "xchief-h4-native", [source], h4)
    (cut,) = build_review_cuts(tmp_path, 1, history_sources=[source])
    assert cut.h1_status == "COMPLETE" and cut.h1_method == "NATIVE_M1_AGGREGATION"
    assert len(cut.h1_candles) == 16
    assert cut.h1_candles[-1].time + 3600 == cut.decision_label
    assert cut.historical_availability is None


def test_bad_provenance_gap_and_native_mismatch_keep_review_unresolved(tmp_path):
    original = tmp_path / "original.json"
    unrelated = tmp_path / "unrelated.json"
    h4 = [(DAY + i * 14400, 9, 13, 7, 10) for i in range(5)]
    m1 = [(DAY + i * 60, 9, 13, 7, 10) for i in range(5 * 240)]
    # One missing minute and a mismatched native high are unrelated failure modes.
    h1 = [(DAY + i * 3600, 9, 13, 7, 10) for i in range(24)]
    h1[0] = (DAY, 9, 14, 7, 10)
    original.write_text(json.dumps({"h4": h4, "m1": m1[1:]}), encoding="utf-8")
    unrelated.write_text(json.dumps({"h4": h4, "h1": h1}), encoding="utf-8")
    export(tmp_path, "xchief-h4-native", [original, unrelated], h4)
    for source in (original, unrelated):
        (cut,) = build_review_cuts(tmp_path, 1, history_sources=[source])
        assert cut.h1_status == "INCOMPLETE"
        assert len(cut.h1_candles) == 12
        assert all(bar.time >= DAY + 14400 for bar in cut.h1_candles)
    unlinked = tmp_path / "unlinked.json"
    unlinked.write_text(json.dumps({"h4": h4, "m1": m1}), encoding="utf-8")
    (cut,) = build_review_cuts(tmp_path, 1, history_sources=[unlinked])
    assert cut.h1_status == "INCOMPLETE" and cut.h1_candles == ()

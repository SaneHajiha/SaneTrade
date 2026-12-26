"""Private review v3. Every fixture is synthetic."""

import json

import pytest

from services.api.blind_review import HOUR, build_review_cuts
from services.api.review_notes import validate_batch
from tools.export_blind_owner_review import render
from tools.export_research_charts import export

DAY = 1773619200


@pytest.fixture
def cuts(tmp_path):
    source = tmp_path / "synthetic.json"
    h1 = [(DAY + i * HOUR, 3400, 3408, 3398, 3406 if i == 3 else 3402) for i in range(36)]
    h4 = [(h1[i][0], 3400, 3408, 3398, h1[i + 3][4]) for i in range(0, 36, 4)]
    source.write_text(json.dumps({"h4": h4, "h1": h1}), encoding="utf-8")
    export(tmp_path, "xchief-h4-native", [source], h4)
    return build_review_cuts(tmp_path, 2, history_sources=[source], archive_pr12=True)


@pytest.fixture
def note(cuts):
    return dict(
        version=3,
        cut_sha256=cuts[0].cut_sha256,
        revision=1,
        time_basis="UNVERIFIED_DST",
        historical_availability=None,
        recorded_utc="2026-03-16T05:10:00.000Z",
        decision_label=DAY + 16 * HOUR,
        visible_through=DAY + 4 * HOUR,
        assessment="CONFIRMED",
        b_bar_open=DAY + HOUR,
        b_level="3398.00",
        identified_label=DAY + 2 * HOUR,
        bos_reference="3404.00",
        bos_h1_close_label=DAY + 4 * HOUR,
        note="SYNTHETIC",
    )


def batch(*records):
    return json.dumps(records).encode()


def test_bound_context_and_round_trip(cuts, note):
    assert cuts[1].h4_context == cuts[0].candles
    assert all(c.time < cuts[1].candles[0].time for c in cuts[1].h4_context)
    html = render(cuts, synthetic=True)
    assert "SYNTHETIC" in html and "__DATA__" not in html
    assert len(validate_batch(batch(note, note | {"revision": 2}), cuts)) == 2
    with pytest.raises(ValueError):
        validate_batch(batch(note, note), cuts)
    assert validate_batch(batch(note | {"bos_reference": "3402.00"}), cuts)[0].revision == 1


@pytest.mark.parametrize(
    "change",
    [
        {"b_level": "1.00"},
        {"b_level": "3401.00"},
        {"b_level": "3398.001"},
        {"b_bar_open": DAY + HOUR + 1},
        {"cut_sha256": "a" * 64},
        {"identified_label": DAY + 4 * HOUR},
        {"identified_label": DAY + 5 * HOUR},
        {"bos_reference": "3406.00"},
        {"bos_reference": "3401.99"},
        {"visible_through": DAY + 3 * HOUR},
        {"decision_label": DAY + 17 * HOUR},
        {"version": 2},
        {"time_basis": "EXPLICIT_UTC"},
        {"owner_approval": True},
        {"assessment": "NO_B"},
        {"assessment": "UNRESOLVED"},
        {
            "assessment": "NO_FRESH_BOS",
            "bos_h1_close_label": None,
            "visible_through": DAY + 16 * HOUR,
        },
    ],
)
def test_mismatched_review_is_rejected(cuts, note, change):
    with pytest.raises(ValueError):
        validate_batch(batch(note | change), cuts)


def test_absence_vs_no_followup_and_unresolved(cuts, note):
    end = note["decision_label"]
    record = note | dict(
        visible_through=end,
        bos_h1_close_label=None,
        assessment="NO_FRESH_BOS",
        bos_reference="3410.00",
    )
    assert validate_batch(batch(record), cuts)
    record.update(identified_label=end, bos_reference=None, assessment="INSUFFICIENT_FOLLOWUP")
    assert validate_batch(batch(record), cuts)
    record.update(b_bar_open=None, b_level=None, identified_label=None, assessment="NO_B")
    assert validate_batch(batch(record), cuts)
    incomplete = (cuts[0].model_copy(update={"h1_status": "INCOMPLETE"}),)
    with pytest.raises(ValueError):
        validate_batch(batch(record), incomplete)
    assert validate_batch(batch(record | {"assessment": "UNRESOLVED"}), incomplete)

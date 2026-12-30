from dataclasses import replace

import pytest

from services.api.fixture_comparator import EngineCandidateMarks, compare_fixture
from services.api.owner_fixtures import ChartMark, OwnerFixture


def test_synthetic_fixture_comparison_reports_exact_deltas_on_same_source():
    start = 1773619200
    payload = {
        "source": "OWNER_REFERENCE",
        "time_basis": "UNVERIFIED_DST",
        "source_sha256": "a" * 64,
        "input_offset_seconds": 0,
        "timeframe": "H4",
        "direction": "DOWN",
        "rationale": "Synthetic comparison fixture",
        "from_time": start,
        "through_time": start + 3600,
        "marks": [
            {"label": "A", "display_time": start, "price": "3412"},
            {"label": "B", "display_time": start + 60, "price": "3400"},
            {"label": "BOX_HIGH", "display_time": start, "price": "3412"},
            {"label": "BOX_LOW", "display_time": start, "price": "3398"},
            {"label": "SWING", "display_time": start + 300, "price": "3405"},
        ],
    }
    reference = OwnerFixture.model_validate(payload)
    candidate = EngineCandidateMarks(
        reference.source_sha256,
        reference.timeframe,
        reference.time_basis,
        reference.input_offset_seconds,
        reference.from_time,
        reference.through_time,
        reference.dataset,
        reference.direction,
        reference.marks,
    )
    assert compare_fixture(reference, candidate) == ()
    choices = list(reference.marks)
    choices[1] = ChartMark(label="B", display_time=start + 120, price="3400")
    choices[2] = ChartMark(label="BOX_HIGH", display_time=start, price="3413")
    choices.pop()
    result = compare_fixture(reference, replace(candidate, marks=tuple(choices)))
    assert [(row.kind, row.owner.label) for row in result] == [
        ("TIME", "B"),
        ("PRICE", "BOX_HIGH"),
        ("MISSING_LABEL", "SWING"),
    ]
    with pytest.raises(ValueError, match="identity"):
        compare_fixture(reference, replace(candidate, source_sha256="b" * 64))

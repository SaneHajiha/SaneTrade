from decimal import Decimal

import pytest

from packages.data.evidence_coverage import EvidenceOutcome, evidence_coverage
from packages.data.lake import Provenance


def test_candidate_layer_report_retains_unknown_and_synthetic_without_inflating_coverage():
    fixture = [
        EvidenceOutcome(
            "event-a", Provenance("RECORDED", "T0", "fixture-recorded"), True, Decimal(".5")
        ),
        EvidenceOutcome(
            "event-b", Provenance("RECORDED", "T1", "fixture-native"), False, Decimal("-1")
        ),
        EvidenceOutcome(
            "event-c", Provenance("RECORDED", "T2", "fixture-external"), False, Decimal("2")
        ),
        EvidenceOutcome(
            "event-d", Provenance("SYNTHETIC", None, "fixture-generated"), False, Decimal("3")
        ),
        EvidenceOutcome("event-e", None, True, None),
    ]
    rows = evidence_coverage(fixture)
    assert [row.tier for row in rows] == ["T0", "T1", "T2", "SYNTHETIC", "MISSING"]
    assert sum(row.share for row in rows) == 1
    assert [row.total_r for row in rows] == [
        Decimal(".5"),
        Decimal("-1"),
        Decimal(2),
        Decimal(3),
        None,
    ]
    assert [row.ambiguous for row in rows] == [1, 0, 0, 0, 1]
    assert all(row.share is None for row in evidence_coverage([]))
    with pytest.raises(ValueError, match="one selected"):
        evidence_coverage(fixture + [fixture[0]])

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.data.treasury_snapshot import parse_treasury_snapshot
from tools.run_treasury_advisory import public_treasury_evidence

RECEIPT = datetime(2026, 12, 12, 8, tzinfo=UTC)
ENTRY = """<entry><content><m:properties>
<d:NEW_DATE>2026-11-09T00:00:00</d:NEW_DATE>
<d:BC_2YEAR>-0.15</d:BC_2YEAR><d:BC_10YEAR m:null="true"/>
</m:properties></content></entry>"""


def xml(rows):
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" '
        'xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">' + rows + "</feed>"
    ).encode()


def test_observation_date_does_not_backdate_availability_or_infer_vintage():
    result = parse_treasury_snapshot(xml(ENTRY), "202611", RECEIPT)
    assert result.available_at == RECEIPT and result.release_at is None
    assert result.provenance == "UNVERIFIED_VINTAGE"
    (row,) = result.observations
    assert row.series.endswith("2Y") and row.value_percent == Decimal("-0.15")


def test_rejects_duplicate_out_of_period_or_entity_inputs():
    for content in (
        xml(ENTRY * 2),
        xml(ENTRY.replace("2026-11", "2026-10")),
        b'<!DOCTYPE feed [<!ENTITY expansion "untrusted">]>' + xml(ENTRY),
    ):
        with pytest.raises(ValueError):
            parse_treasury_snapshot(content, "202611", RECEIPT)


def test_advisory_never_receives_stale_or_unreceived_public_macro_evidence():
    fresh = datetime(2026, 11, 12, 8, tzinfo=UTC)
    result = parse_treasury_snapshot(xml(ENTRY), "202611", fresh)
    assert public_treasury_evidence(result, fresh - timedelta(seconds=1)) == ()
    (known,) = public_treasury_evidence(result, fresh)
    assert known.source == "PUBLIC" and known.available_at == fresh and known.topic == "macro"
    assert public_treasury_evidence(result, RECEIPT) == ()

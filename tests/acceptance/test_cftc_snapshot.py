import json
from datetime import UTC, datetime

import pytest

from tools.fetch_cftc_gold_snapshot import CODE, CONTRACT, FIELDS, PERIOD, normalize

DAY = datetime(2026, 12, 12, 8, tzinfo=UTC)
ROW = {CODE: CONTRACT, PERIOD: "2026-11-03T00:00:00.000", **dict.fromkeys(FIELDS, "123")}


def test_futures_observations_keep_receipt_separate_from_report_date():
    result = normalize(json.dumps([ROW]).encode(), "202611", DAY)
    assert result["available_at"] == DAY.isoformat()
    assert result["release_at"] is None
    assert result["observations"] == [{"observed_on": "2026-11-03", **dict.fromkeys(FIELDS, 123)}]


def test_rejects_mixed_contracts_and_duplicate_dates():
    for rows in ([ROW | {CODE: "different"}], [ROW, ROW]):
        with pytest.raises(ValueError):
            normalize(json.dumps(rows).encode(), "202611", DAY)

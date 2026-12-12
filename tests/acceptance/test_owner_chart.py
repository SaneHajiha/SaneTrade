import hashlib
import json
from datetime import UTC, date, datetime

import pytest

from services.api.owner_chart import chart


def test_reviewed_snapshot_validates_hash_and_bounds(tmp_path):
    day = date(2026, 3, 16)
    target = tmp_path / "XAUUSD.p" / "H4" / day.isoformat()
    target.mkdir(parents=True)
    at = int(datetime(2026, 3, 16, tzinfo=UTC).timestamp())
    payload = {
        "provenance": "XCHIEF_REVIEWED",
        "symbol": "XAUUSD.p",
        "time_basis": "EXPLICIT_UTC",
        "candles": [{"time": at, "open": 2, "high": 4, "low": 1, "close": 3}],
    }
    data = json.dumps(payload).encode()
    sha = hashlib.sha256(data).hexdigest()
    file = target / (sha + ".json")
    file.write_bytes(data)
    assert chart(tmp_path, "H4", day).source_sha256 == sha
    file.write_bytes(data + b"\n")
    with pytest.raises(ValueError, match="identity"):
        chart(tmp_path, "H4", day)


def test_native_chart_cannot_enter_reviewed_reader(tmp_path):
    day = date(2026, 3, 16)
    target = tmp_path / "XAUUSD.p" / "M1" / day.isoformat()
    target.mkdir(parents=True)
    payload = {
        "provenance": "XCHIEF_DERIVED_M1",
        "symbol": "XAUUSD.p",
        "time_basis": "UNVERIFIED_DST",
        "quality": "H4_CLOSE_AND_VOLUME_MISMATCH",
        "input_sha256": ["b" * 64, "c" * 64],
        "candles": [
            {
                "time": int(datetime(2026, 3, 16, tzinfo=UTC).timestamp()),
                "open": 2,
                "high": 4,
                "low": 1,
                "close": 3,
            }
        ],
    }
    data = json.dumps(payload).encode()
    sha = hashlib.sha256(data).hexdigest()
    (target / (sha + ".json")).write_bytes(data)
    source = chart(tmp_path, "M1", day, "xchief-m1-derived")
    assert (source.dataset, source.time_basis, source.source_sha256) == (
        "xchief-m1-derived",
        "UNVERIFIED_DST",
        sha,
    )
    assert source.input_sha256 == payload["input_sha256"]
    with pytest.raises(ValueError, match="provenance"):
        chart(tmp_path, "M1", day)

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from services.api.market_snapshot import market_snapshot


def test_market_snapshot_uses_only_consecutive_native_candles(tmp_path: Path) -> None:
    start = datetime(2026, 11, 9, tzinfo=UTC)
    assert market_snapshot(tmp_path).last_bar_label_s is None

    def save_day(offset: int, hours: list[int]) -> None:
        day = start + timedelta(days=offset)
        path = tmp_path / "xchief-h4-native" / "XAUUSD.p" / "H4" / day.date().isoformat()
        path.mkdir(parents=True)
        raw = json.dumps(
            {
                "provenance": "XCHIEF_NATIVE_H4",
                "symbol": "XAUUSD.p",
                "time_basis": "UNVERIFIED_DST",
                "quality": "BROKER_H4_UNVERIFIED_DST",
                "input_sha256": ["b" * 64],
                "candles": [
                    {
                        "time": int((day + timedelta(hours=hour)).timestamp()),
                        "open": 3400,
                        "close": 3400,
                        "high": 3402,
                        "low": 3399,
                    }
                    for hour in hours
                ],
            }
        ).encode()
        (path / (hashlib.sha256(raw).hexdigest() + ".json")).write_bytes(raw)

    save_day(0, [0, 4, 8, 12, 16, 20])
    save_day(1, [0, 4, 8, 12, 16, 20])
    save_day(2, [0, 4, 8])
    snapshot = market_snapshot(tmp_path)
    assert snapshot.consecutive_bars == 15
    assert snapshot.atr14_sma_usd == Decimal(3)
    assert snapshot.close_usd == Decimal(3400)
    assert snapshot.time_basis == "UNVERIFIED_DST"

    save_day(3, [0, 4])
    snapshot = market_snapshot(tmp_path)
    assert snapshot.consecutive_bars == 2
    assert snapshot.atr14_sma_usd is None

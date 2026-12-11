import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from services.api.capture_status import read_capture_status


def test_synthetic_projection_alerts_for_stale_and_disk(tmp_path: Path) -> None:
    time = datetime(2026, 3, 16, tzinfo=UTC)
    path = tmp_path / "synthetic-status.json"
    record = {
        "replicated_batches": 2,
        "observed_rows_with_overlap": 10,
        "unverified_windows": 1,
        "last_tick_server_msc": 9,
        "last_tick_batch_receipt_utc": time.isoformat(),
        "dst": "UNVERIFIED_DST",
        "transfer_utc": time.isoformat(),
        "capture_utc": time.isoformat(),
        "capture_state": "CONNECTED",
        "windows_free_bytes": 4 * 1024**3,
        "core_free_bytes": 4 * 1024**3,
    }
    path.write_text(json.dumps(record))
    assert read_capture_status(path, time).status == "active"
    stale = read_capture_status(path, time + timedelta(seconds=91))
    assert stale.status == "stale"
    assert stale.reasons == ("capture_stale",)
    record["windows_free_bytes"] = 2 * 1024**3
    path.write_text(json.dumps(record))
    assert read_capture_status(path, time).reasons == ("disk_headroom_low",)
    record["dst"] = "passed"
    path.write_text(json.dumps(record))
    assert read_capture_status(path, time).status == "unavailable"

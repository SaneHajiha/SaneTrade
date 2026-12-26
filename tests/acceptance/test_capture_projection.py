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
        "last_tick_server_msc": int(time.timestamp() * 1000),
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
    record["windows_free_bytes"] = 4 * 1024**3
    for offset in (-168, 168):
        record["last_tick_server_msc"] = int((time + timedelta(hours=offset)).timestamp() * 1000)
        path.write_text(json.dumps(record))
        backlog = read_capture_status(path, time)
        assert backlog.reasons == ("tick_label_divergence",)
        assert backlog.status == "degraded" and backlog.tick_flow == "UNKNOWN"
    record["last_tick_server_msc"] = None
    path.write_text(json.dumps(record))
    assert read_capture_status(path, time).reasons == ("tick_label_missing",)
    record["dst"] = "passed"
    path.write_text(json.dumps(record))
    assert read_capture_status(path, time).status == "unavailable"


def test_verified_session_cannot_hide_capture_failure(tmp_path):
    from infra.raw_replication import offset_bounds
    from services.api.telemetry import capture_metrics

    now = datetime(2026, 3, 16, tzinfo=UTC)
    assert offset_bounds(
        now, now + timedelta(milliseconds=40), (now + timedelta(milliseconds=10)).isoformat()
    ) == (-10, 30)
    assert offset_bounds(now, now, None) is None
    assert offset_bounds(now, now + timedelta(seconds=30), now.isoformat()) is None
    path = tmp_path / "status.json"
    payload = dict(
        replicated_batches=17,
        observed_rows_with_overlap=24,
        unverified_windows=2,
        last_tick_server_msc=None,
        last_tick_batch_receipt_utc=None,
        dst="UNVERIFIED_DST",
        transfer_utc=now.isoformat(),
        capture_utc=now.isoformat(),
        capture_state="CONNECTED",
        windows_free_bytes=5 * 1024**3,
        core_free_bytes=6 * 1024**3,
        windows_minus_core_ms=[-10, 30],
    )
    path.write_text(json.dumps(payload))
    assert read_capture_status(path, now).tick_flow == "UNKNOWN"
    session = dict(
        symbol="XAUUSD.p",
        basis="XCHIEF_EXPLICIT_UTC",
        source_sha256="b" * 64,
        start=now.isoformat(),
        end=(now + timedelta(hours=1)).isoformat(),
    )
    for status, flow in [("OPEN", "QUIET"), ("CLOSED", "EXPECTED_PAUSE")]:
        path.with_suffix(".session.json").write_text(json.dumps(dict(session, status=status)))
        report = read_capture_status(path, now)
        assert report.tick_flow == flow
        assert ("open_market_quiet" in report.reasons) == (status == "OPEN")
        assert "sanetrade_storage_free_bytes" in capture_metrics(report)
    payload["last_tick_batch_receipt_utc"] = now.isoformat()
    payload["last_tick_server_msc"] = int((now - timedelta(hours=31)).timestamp() * 1000)
    path.write_text(json.dumps(payload))
    closed_with_new_receipt = read_capture_status(path, now)
    assert closed_with_new_receipt.tick_flow == "EXPECTED_PAUSE"
    assert closed_with_new_receipt.observation is not None
    assert closed_with_new_receipt.observation.last_tick_batch_receipt_utc == now
    assert read_capture_status(path, now + timedelta(seconds=91)).status == "stale"
    assert read_capture_status(path, now + timedelta(hours=1)).market == "UNKNOWN"

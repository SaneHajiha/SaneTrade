import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import SecretStr

from infra.backup_raw_replica import capture_incident, monitor
from services.api.bot_delivery import Bot, ProviderRejected, dispatch_one, enqueue, open_queue
from services.api.capture_status import CaptureStatus
from services.api.research_approval import ResearchApprovals
from services.api.telemetry import capture_metrics


def test_synthetic_research_proof_is_bound_to_actor_signal_price_and_lifetime(tmp_path):
    proofs = ResearchApprovals(tmp_path / "synthetic.sqlite3", bytes(32))
    digest = "a" * 64
    token = proofs.issue("synthetic-owner", digest, 1000, 3, 110, 100)
    assert not proofs.consume(token, "other-account", digest, 1000, 101)
    assert not proofs.consume(token, "synthetic-owner", "b" * 64, 1000, 101)
    assert not proofs.consume(token, "synthetic-owner", digest, 1004, 101)
    swapped = token[:50] + ("0" if token[50] != "0" else "1") + token[51:]
    assert not proofs.consume(swapped, "synthetic-owner", digest, 1000, 101)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda _: proofs.consume(token, "synthetic-owner", digest, 997, 101), range(2))
        )
    assert sorted(results) == [False, True]
    expired = proofs.issue("synthetic-owner", digest, 1000, 3, 110, 100)
    assert not proofs.consume(expired, "synthetic-owner", digest, 1000, 110)


def test_synthetic_notification_fallback_only_follows_definitive_rejection(tmp_path):
    requests = []

    def rejected(*args):
        raise ProviderRejected(403)

    def unknown(*args):
        raise TimeoutError

    def sent(host, path, body):
        requests.append(body)
        return {"ok": True, "result": {"message_id": 1}}

    primary = Bot("bale", SecretStr("123456:synthetic_fixture"), 8, rejected)
    other = Bot("telegram", SecretStr("123456:synthetic_fixture"), 9, sent)
    conn = open_queue(tmp_path / "synthetic.sqlite3")
    try:
        enqueue(conn, primary, uuid4(), "DAILY_HEALTH")
        assert dispatch_one(conn, primary, fallback=other) == "failed"
        assert dispatch_one(conn, primary, fallback=other) == "idle"
        assert dispatch_one(conn, other) == "sent"
        timeout = Bot("bale", primary.token, 8, unknown)
        enqueue(conn, timeout, uuid4(), "DAILY_HEALTH")
        assert dispatch_one(conn, timeout, fallback=other) == "unknown"
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM notification_delivery WHERE channel='telegram'"
            ).fetchone()[0]
            == 1
        )
        assert len(requests) == 1
    finally:
        conn.close()


def test_synthetic_watchdog_distinguishes_transfer_capture_and_clock(tmp_path, capsys):
    now = datetime(2026, 12, 14, tzinfo=UTC)
    previous = tmp_path / "state"
    projection = tmp_path / "projection"
    monitor(projection, previous, now=now)
    assert "UNKNOWN" in capsys.readouterr().err
    record = {
        "transfer_utc": now.isoformat(),
        "capture_utc": (now - timedelta(seconds=91)).isoformat(),
        "capture_state": "CONNECTED",
        "core_free_bytes": 4 * 1024**3,
        "windows_free_bytes": 4 * 1024**3,
    }
    projection.write_text(json.dumps(record))
    monitor(projection, previous, now=now)
    monitor(projection, previous, now=now)
    assert capsys.readouterr().err.count("CAPTURE_STALE") == 1
    assert capture_incident(projection, now + timedelta(seconds=181)) == "TRANSFER_STALE"
    assert capture_incident(projection, now - timedelta(seconds=6)) == "CLOCK_SKEW"
    record["capture_utc"] = now.isoformat()
    projection.write_text(json.dumps(record))
    monitor(projection, previous, now=now)
    assert "OK" in capsys.readouterr().out


def test_synthetic_capture_gauges_expose_no_sources_or_times():
    metrics = capture_metrics(CaptureStatus(status="stale", reasons=("capture_stale",)))
    assert "sanetrade_capture_active 0" in metrics
    assert "sanetrade_capture_heartbeat_stale 1" in metrics
    assert "sanetrade_replication_heartbeat_stale 0" in metrics


def test_local_monitor_uses_configured_disk_headroom_and_dedup(tmp_path, capsys):
    import json

    now = datetime(2026, 12, 30, tzinfo=UTC)
    live = tmp_path / "status.json"
    previous = tmp_path / "last"
    live.write_text(
        json.dumps(
            {
                "transfer_utc": now.isoformat(),
                "capture_utc": now.isoformat(),
                "capture_state": "CONNECTED",
                "core_free_bytes": 4 * 1024**3,
                "windows_free_bytes": 9 * 1024**3,
            }
        )
    )
    assert capture_incident(live, now) == "OK"
    for _ in range(2):
        monitor(live, previous, now=now, disk_warning_bytes=5 * 1024**3)
    assert capsys.readouterr().err.count("DISK_HEADROOM_LOW") == 1

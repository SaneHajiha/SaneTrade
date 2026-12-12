from contextlib import closing
from datetime import UTC, datetime, timedelta

from pydantic import SecretStr

from services.api import bot_delivery
from services.api.bot_delivery import Bot, open_queue
from services.api.capture_status import CaptureStatus
from services.api.notification_center import ChannelPreferences, DeliveryHistory, WeeklyHealth
from services.api.notification_worker import scheduled, tick, write_history


def test_restart_deduplicates_an_active_incident_and_recovers(tmp_path, monkeypatch):
    wall = [1000.0]
    monkeypatch.setattr(bot_delivery, "time", lambda: wall[0])
    deliveries = []

    def transport(host, path, body):
        deliveries.append(body)
        return {"ok": True, "result": {"message_id": 1}}

    bot = Bot("telegram", SecretStr("123456:synthetic_fixture"), 44, transport)
    prefs = ChannelPreferences(recorder_stale=True)
    stale = CaptureStatus(status="stale", reasons=("capture_stale",))
    healthy = CaptureStatus(status="active")
    now = datetime(2026, 12, 13, tzinfo=UTC)
    queue = tmp_path / "queue"
    with closing(open_queue(queue)) as conn:
        assert tick(conn, bot, prefs, stale, now) == "disabled"
        prefs.enabled = True
        assert tick(conn, bot, prefs, stale, now) == "sent"
    wall[0] += 2
    with closing(open_queue(queue)) as conn:
        assert tick(conn, bot, prefs, stale, now) == "idle"
        assert tick(conn, bot, prefs, healthy, now) == "idle"
        assert tick(conn, bot, prefs, stale, now) == "sent"
        history = tmp_path / "public-projection.json"
        write_history(conn, history)
        data = DeliveryHistory.model_validate_json(history.read_bytes())
    assert len(deliveries) == len(data.records) == 2
    assert deliveries[0]["text"] != deliveries[1]["text"]
    assert all(row.state == "sent" and row.attempts == 1 for row in data.records)
    assert "chat" not in history.read_text(encoding="utf-8")


def test_schedules_use_tehran_and_stable_keys():
    prefs = ChannelPreferences(
        daily_health_tehran="03:30", weekly_health=WeeklyHealth(weekday=6, tehran_time="03:30")
    )
    now = datetime(2026, 12, 13, tzinfo=UTC)
    due = scheduled(prefs, now)
    assert [kind for kind, _ in due] == ["DAILY_HEALTH", "WEEKLY_HEALTH"]
    assert due == scheduled(prefs, now + timedelta(minutes=4))
    assert scheduled(prefs, now + timedelta(minutes=5)) == []
    assert {key for _, key in due}.isdisjoint(
        key for _, key in scheduled(prefs, now + timedelta(days=1))
    )

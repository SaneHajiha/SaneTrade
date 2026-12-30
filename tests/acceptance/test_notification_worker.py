from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from services.api import bot_delivery
from services.api.bot_delivery import Bot, open_queue
from services.api.capture_status import CaptureStatus
from services.api.notification_center import ChannelPreferences, DeliveryHistory, WeeklyHealth
from services.api.notification_worker import dispatcher_lease, scheduled, tick, write_history


def test_notification_dispatcher_holds_one_lease_per_shared_directory(tmp_path):
    with dispatcher_lease(tmp_path):
        with pytest.raises(SystemExit, match="already owns"):
            with dispatcher_lease(tmp_path):
                pytest.fail("The second dispatcher acquired the shared queue")
        with closing(open_queue(tmp_path / "operations.sqlite3")):
            pass
    with dispatcher_lease(tmp_path):
        pass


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


def test_standby_only_drains_rejected_primary_and_never_ambiguous(tmp_path):
    import secrets
    from uuid import uuid4

    import pytest
    from pydantic import ValidationError

    from services.api.bot_delivery import ProviderRejected, enqueue
    from services.api.notification_center import NotificationPreferences

    calls = []

    def reject(*_):
        raise ProviderRejected(403)

    def timeout(*_):
        raise TimeoutError

    def accept(host, path, body):
        calls.append(body["text"])
        return {"ok": True, "result": {"message_id": 1}}

    value = SecretStr("123456:" + secrets.token_urlsafe(27))
    primary = Bot("telegram", value, 17, reject)
    standby = Bot("bale", value, 19, accept)
    prefs = ChannelPreferences(enabled=True, recorder_stale=True, fallback_to_other=True)
    with pytest.raises(ValidationError):
        NotificationPreferences(telegram=prefs, bale=ChannelPreferences(enabled=True))
    stale = CaptureStatus(status="stale", reasons=("capture_stale",))
    now = datetime(2026, 3, 16, tzinfo=UTC)
    for index, bot in enumerate([primary, Bot("telegram", value, 17, timeout)]):
        with closing(open_queue(tmp_path / str(index))) as db:
            enqueue(db, standby, uuid4(), "DAILY_HEALTH")
            assert tick(db, bot, prefs, stale, now, standby) == (
                "failed" if not index else "unknown"
            )
            assert tick(db, bot, prefs, stale, now, standby) == "idle"
            assert len(calls) == 1
            assert db.execute(
                "SELECT state FROM notification_delivery WHERE kind='DAILY_HEALTH'"
            ).fetchone() == ("queued",)


def test_synthetic_local_refusal_before_transport_and_expiration(tmp_path, monkeypatch):
    from uuid import uuid4

    import pytest

    from services.api.bot_delivery import PayloadTooLong, PrivatePayload, dispatch_one, enqueue

    for channel in ("bale", "telegram"):
        calls = []

        def transport(host, path, body, calls=calls):
            calls.append(1)
            return {"ok": True, "result": {"message_id": 0}}

        bot = Bot(channel, SecretStr("123456:synthetic_fixture"), 44, transport)
        for text in [
            "otpauth://totp/example",
            "123456:synthetic_fixture",
            "api key = synthetic",
            "شماره حساب: ۱",
            "pas\u200b sword=synthetic".replace(" ", ""),
        ]:
            with pytest.raises(PrivatePayload, match="^Private text blocked$"):
                bot.send(uuid4(), "MANUAL_TEXT", content=text)
        for image, length in ((None, 2048), (b"SYNTHETIC", 512)):
            with pytest.raises(PayloadTooLong):
                bot.send(uuid4(), "MANUAL_TEXT", content="📊" * length, image=image)
        with closing(open_queue(tmp_path / channel)) as conn:
            clock = iter((0.0, 299.0, 300.0))
            monkeypatch.setattr(bot_delivery, "time", lambda clock=clock: next(clock))
            enqueue(conn, bot, uuid4(), "CAPTURE_STALE")
            assert dispatch_one(conn, bot) == "expired"
        assert not calls
        with pytest.raises(OSError):
            bot.send(uuid4(), "MANUAL_TEXT", content="SYNTHETIC")
        assert calls == [1]


def test_security_owner_routing_priority_quiet_and_dedup(tmp_path, monkeypatch):
    from uuid import uuid4

    from services.api.bot_delivery import enqueue
    from services.api.notification_center import QuietHours

    now = datetime(2026, 12, 12, 20, tzinfo=UTC)  # 23:30 in Tehran
    wall = [now.timestamp()]
    monkeypatch.setattr(bot_delivery, "time", lambda: wall[0])
    deliveries = []

    def fixture(host, path, body):
        deliveries.append(body["text"])
        return {"ok": True, "result": {"message_id": 1}}

    telegram = Bot("telegram", SecretStr("123456:synthetic_fixture"), 44, fixture)
    bale = Bot("bale", SecretStr("123456:synthetic_fixture"), 45, fixture)
    prefs = ChannelPreferences(
        enabled=True,
        security_login=True,
        security_password_changed=True,
        quiet_hours=QuietHours(starts="23:00", ends="07:00"),
    )
    ordinary = ChannelPreferences(enabled=True)
    capture = CaptureStatus(status="active")
    keys = ((uuid4(), "SECURITY_LOGIN"), (uuid4(), "SECURITY_PASSWORD_CHANGED"))
    queue = tmp_path / "queue"
    with closing(open_queue(queue)) as db:
        enqueue(db, telegram, uuid4(), "DAILY_HEALTH", lifetime_seconds=86400)
        assert (
            tick(db, telegram, prefs, capture, now, security_events=keys, security_enabled=True)
            == "quiet"
        )
        assert not deliveries
        assert (
            tick(db, bale, ordinary, capture, now, security_events=keys, security_enabled=True)
            == "idle"
        )
    morning = now + timedelta(hours=8)
    wall[0] = morning.timestamp()
    with closing(open_queue(queue)) as db:
        assert (
            tick(db, telegram, prefs, capture, morning, security_events=keys, security_enabled=True)
            == "sent"
        )
        assert "تغییر رمز" in deliveries[0]
        wall[0] += 2
        assert (
            tick(db, telegram, prefs, capture, morning, security_events=keys, security_enabled=True)
            == "sent"
        )
        assert "ورود موفق" in deliveries[1]
        assert db.execute(
            "SELECT COUNT(*) FROM notification_delivery WHERE kind LIKE 'SECURITY_%'"
        ).fetchone() == (2,)


def test_owner_detail_expiry_and_private_projection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from fastapi import HTTPException, Response

    from services.api import notification_center
    from services.api.bot_delivery import dispatch_one, enqueue
    from services.api.notification_center import HistoryProjection

    issued = datetime.now(UTC)
    monkeypatch.setattr(bot_delivery, "time", lambda: issued.timestamp())
    sent = []
    test_token = f"123456:{uuid4().hex}"

    def transport(host, path, body):
        sent.append(body["text"])
        return {"ok": True, "result": {"message_id": 1}}

    bot = Bot("bale", SecretStr(test_token), 8182317, transport)
    history = tmp_path / "history.json"
    key = uuid4()
    with closing(open_queue(tmp_path / "queue")) as conn:
        enqueue(conn, bot, key, "TRANSFER_STALE", lifetime_seconds=60)
        assert dispatch_one(conn, bot, detail_links=True) == "sent"
        enqueue(conn, bot, key, "TRANSFER_STALE", lifetime_seconds=60)
        assert dispatch_one(conn, bot, detail_links=True) == "idle"
        write_history(conn, history)

    projection = HistoryProjection.model_validate_json(history.read_bytes())
    (detail,) = projection.details
    assert detail.detail_id != key
    assert detail.expires_at == issued + timedelta(seconds=60)
    assert sent[0].endswith(f"https://trade.sanehajiha.ir/login#notification/{detail.detail_id}")
    assert len(sent) == 1
    assert test_token not in sent[0] + history.read_text(encoding="utf-8")
    assert "8182317" not in sent[0] + history.read_text(encoding="utf-8")

    settings = SimpleNamespace(
        notification_detail_links_enabled=True,
        notification_history_file=history,
    )
    request = SimpleNamespace(
        state=SimpleNamespace(),
        app=SimpleNamespace(state=SimpleNamespace(settings=settings, engine=object())),
    )
    response = Response()
    with pytest.raises(HTTPException) as anonymous:
        notification_center.delivery_detail(detail.detail_id, request, response)
    assert anonymous.value.status_code == 403
    request.state.verified_role = "analyst"
    with pytest.raises(HTTPException) as analyst:
        notification_center.delivery_detail(detail.detail_id, request, response)
    assert analyst.value.status_code == 403
    request.state.verified_role = "owner"
    assert notification_center.delivery_detail(detail.detail_id, request, response) == detail
    assert response.headers["Cache-Control"] == "no-store"
    assert notification_center.delivery_history(request).model_dump().keys() == {"records"}
    settings.notification_detail_links_enabled = False
    with pytest.raises(HTTPException) as disabled:
        notification_center.delivery_detail(detail.detail_id, request, response)
    assert disabled.value.status_code == 404
    settings.notification_detail_links_enabled = True

    class Deadline(datetime):
        @classmethod
        def now(cls, tz=None):
            return detail.expires_at

    monkeypatch.setattr(notification_center, "datetime", Deadline)
    with pytest.raises(HTTPException) as expired:
        notification_center.delivery_detail(detail.detail_id, request, response)
    assert expired.value.status_code == 404

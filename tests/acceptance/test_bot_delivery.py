from contextlib import closing
from uuid import uuid4

from pydantic import SecretStr

from services.api.bot_delivery import Bot, RetryLater, dispatch_one, enqueue, open_queue


def test_durable_queue_never_repeats_ambiguous_send(tmp_path):
    seen = []

    def transport(host, path, body):
        seen.append((host, path.rsplit("/", 1)[-1], body["chat_id"]))
        if host == "api.telegram.org":
            raise OSError("Unconfirmed")
        return {"ok": True, "result": {"message_id": 1}}

    sample = SecretStr("123456:synthetic_fixture")
    one = Bot("bale", sample, 303, transport)
    two = Bot("telegram", sample, 404, transport)
    key = uuid4()
    with closing(open_queue(tmp_path / "synthetic-queue")) as conn:
        for bot in (one, two):
            enqueue(conn, bot, key, "CAPTURE_STALE")
            enqueue(conn, bot, key, "CAPTURE_STALE")
        assert dispatch_one(conn, one) == "sent"
        assert dispatch_one(conn, two) == "unknown"
    with closing(open_queue(tmp_path / "synthetic-queue")) as resumed:
        assert dispatch_one(resumed, one) == dispatch_one(resumed, two) == "idle"
    assert seen == [("tapi.bale.ai", "sendMessage", 303), ("api.telegram.org", "sendMessage", 404)]


def test_explicit_rate_limit_and_private_nonce(tmp_path):
    code = "c" * 24
    count = 0

    def transport(host, path, body):
        nonlocal count
        if path.endswith("/getMe"):
            return {"ok": True, "result": {"is_bot": True}}
        if path.endswith("/getUpdates"):
            return {
                "ok": True,
                "result": [
                    {"message": {"text": "/start " + code, "chat": {"type": "private", "id": 101}}},
                    {"message": {"text": "/start " + code, "chat": {"type": "group", "id": 102}}},
                ],
            }
        count += 1
        raise RetryLater(15)

    token = SecretStr("123456:synthetic_fixture")
    bot = Bot("telegram", token, None, transport)
    assert bot.discover(code) == 101
    active = Bot("telegram", token, 101, transport)
    with closing(open_queue(tmp_path / "synthetic-db")) as conn:
        enqueue(conn, active, uuid4(), "DISK_HEADROOM_LOW")
        assert dispatch_one(conn, active) == "queued"
        assert dispatch_one(conn, active) == "idle" and count == 1

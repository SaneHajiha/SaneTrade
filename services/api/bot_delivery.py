"""Restricted multi-provider operational notifications, with a durable send intent."""

import http.client
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import SecretStr

from packages.data.content_policy import private_content
from services.api.notifications import TEMPLATES, Incident

type Channel = Literal["bale", "telegram"]
type Health = Literal["active", "degraded", "stale", "unavailable"]
HOSTS: dict[Channel, str] = {"bale": "tapi.bale.ai", "telegram": "api.telegram.org"}
HEALTH_LABELS: dict[Health, str] = {
    "active": "فعال",
    "degraded": "دارای هشدار",
    "stale": "به‌روزرسانی با تأخیر",
    "unavailable": "در دسترس نیست",
}
METHODS = frozenset({"getMe", "getUpdates", "sendMessage", "sendPhoto"})
type BotPayload = dict[str, int | str | bytes]


class RetryLater(OSError):
    def __init__(self, seconds: int) -> None:
        super().__init__("Provider rate limit")
        self.seconds = min(3600, max(1, seconds))


class ProviderRejected(OSError):
    def __init__(self, status: int) -> None:
        super().__init__("Provider rejected bot API request")
        self.status = status


class PrivatePayload(ValueError):
    """The request was blocked locally, before provider contact."""


class PayloadTooLong(ValueError):
    """The provider was never contacted for this locally rejected notification."""


def _wire(payload: BotPayload) -> tuple[str, bytes]:
    if "photo" in payload:
        image = payload["photo"]
        if not isinstance(image, bytes):
            raise ValueError("Expected bounded chart image bytes")
        boundary = uuid4().hex
        prefix = b""
        for field in ("chat_id", "caption"):
            value = payload[field]
            if isinstance(value, bytes):
                raise ValueError("Invalid photo field")
            prefix += (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'
            ).encode()
        prefix += (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="photo"; filename="chart.png"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode()
        return (
            "multipart/form-data; boundary=" + boundary,
            prefix + image + f"\r\n--{boundary}--\r\n".encode(),
        )
    return "application/json", json.dumps(payload).encode()


def bot_http(host: str, path: str, payload: BotPayload) -> dict[str, Any]:
    try:
        content_type, request = _wire(payload)
        with closing(http.client.HTTPSConnection(host, timeout=15)) as conn:
            conn.request("POST", path, request, {"Content-Type": content_type})
            with conn.getresponse() as response:
                status = response.status
                body = response.read(64 * 1024 + 1)
        if status not in (200, 429):
            raise ProviderRejected(status)
        if len(body) > 64 * 1024:
            raise ValueError
        reply = json.loads(body)
        if not isinstance(reply, dict):
            raise ValueError
        if status == 429:
            parameters = reply.get("parameters")
            delay = parameters.get("retry_after") if isinstance(parameters, dict) else None
            raise RetryLater(delay if type(delay) is int else 60)
        if reply.get("ok") is not True:
            raise ValueError
        return reply
    except (RetryLater, ProviderRejected):
        raise
    except (OSError, ValueError, http.client.HTTPException):
        raise OSError("Unconfirmed provider response") from None


@dataclass(frozen=True)
class Bot:
    channel: Channel
    token: SecretStr
    approved_chat: int | None
    transport: Callable[[str, str, BotPayload], dict[str, Any]] = bot_http

    def _invoke(self, method: str, arguments: BotPayload) -> Any:
        secret = self.token.get_secret_value()
        if method not in METHODS or not re.fullmatch(r"[0-9]{1,32}:[A-Za-z0-9_-]{8,128}", secret):
            raise ValueError("Invalid bot configuration")
        reply = self.transport(HOSTS[self.channel], f"/bot{secret}/{method}", arguments)
        if reply.get("ok") is not True:
            raise OSError("Unconfirmed provider response")
        return reply.get("result")

    def discover(self, code: str) -> int:
        if not re.fullmatch(r"[a-f0-9]{24}", code):
            raise ValueError("Invalid ownership challenge")
        identity = self._invoke("getMe", {})
        if not isinstance(identity, dict) or identity.get("is_bot") is not True:
            raise OSError("Provider did not verify the bot")
        updates = self._invoke("getUpdates", {"limit": 100, "timeout": 0})
        if not isinstance(updates, list):
            raise OSError("Provider returned an invalid discovery envelope")
        matches = set()
        for update in updates:
            message = update.get("message") if isinstance(update, dict) else None
            if not isinstance(message, dict) or message.get("text") != f"/start {code}":
                continue
            chat = message.get("chat")
            if (
                isinstance(chat, dict)
                and chat.get("type") == "private"
                and type(chat.get("id")) is int
            ):
                matches.add(chat["id"])
        if len(matches) != 1:
            raise OSError("The private ownership challenge has not resolved to one chat")
        return int(matches.pop())

    def public_username(self) -> str | None:
        identity = self._invoke("getMe", {})
        if not isinstance(identity, dict) or identity.get("is_bot") is not True:
            return None
        name = identity.get("username")
        return name if isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_]{3,64}", name) else None

    def poll_invitations(self, offset: int) -> tuple[int, list[tuple[str, int]]]:
        updates = self._invoke("getUpdates", {"offset": offset, "limit": 20, "timeout": 0})
        if not isinstance(updates, list) or len(updates) > 20:
            raise OSError("Invalid bot update envelope")
        invitations = []
        for update in updates:
            if not isinstance(update, dict) or type(update.get("update_id")) is not int:
                raise OSError("Invalid bot update cursor")
            ident = update["update_id"]
            if ident < offset:
                continue
            offset = ident + 1
            message = update.get("message")
            if not isinstance(message, dict):
                continue
            chat, sender = message.get("chat"), message.get("from")
            content = message.get("text")
            if (
                isinstance(chat, dict)
                and chat.get("type") == "private"
                and type(chat.get("id")) is int
                and 0 < chat["id"] < 2**63
                and isinstance(sender, dict)
                and sender.get("id") == chat["id"]
                and sender.get("is_bot") is not True
                and isinstance(content, str)
                and (match := re.fullmatch(r"/start[ \t]+([a-f0-9]{36})", content.strip()))
            ):
                invitations.append((match[1], chat["id"]))
        return offset, invitations

    def send(
        self,
        key: UUID,
        incident: Incident,
        health: Health | None = None,
        *,
        content: str | None = None,
        image: bytes | None = None,
        detail: UUID | None = None,
    ) -> int:
        if self.approved_chat is None:
            raise ValueError("A private destination must be explicitly configured")
        if content and (self.token.get_secret_value() in content or private_content(content)):
            raise PrivatePayload("Private text blocked")
        body = TEMPLATES[incident]
        if health is not None:
            body += "\nوضعیت هنگام ثبت گزارش: " + HEALTH_LABELS[health]
        if content:
            body += "\n" + content
        body += "\nشناسهٔ رخداد " + str(key)
        if detail is not None:
            body += f"\nhttps://trade.sanehajiha.ir/login#notification/{detail}"
        limit = 4096 if image is None else 1024
        if len(body.encode("utf-16-le")) // 2 > limit:
            raise PayloadTooLong("Message exceeds the provider character limit")
        if image is None:
            receipt = self._invoke("sendMessage", {"chat_id": self.approved_chat, "text": body})
        else:
            receipt = self._invoke(
                "sendPhoto", {"chat_id": self.approved_chat, "caption": body, "photo": image}
            )
        if (
            not isinstance(receipt, dict)
            or type(receipt.get("message_id")) is not int
            or receipt["message_id"] <= 0
        ):
            raise OSError("Provider did not return a valid receipt")
        return int(receipt["message_id"])


def open_queue(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_delivery (
            channel TEXT NOT NULL, id TEXT NOT NULL, kind TEXT NOT NULL, chat INTEGER NOT NULL,
            state TEXT NOT NULL, ready_at REAL NOT NULL, expires_at REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, receipt INTEGER,
            PRIMARY KEY(channel, id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_cooldown (
            channel TEXT PRIMARY KEY, until REAL NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_context (
            channel TEXT NOT NULL, id TEXT NOT NULL, health TEXT NOT NULL,
            PRIMARY KEY(channel, id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_detail (
            channel TEXT NOT NULL, delivery_id TEXT NOT NULL, id TEXT NOT NULL UNIQUE,
            expires_at REAL NOT NULL, PRIMARY KEY(channel, delivery_id)
        )
    """)
    return conn


def enqueue(
    conn: sqlite3.Connection,
    bot: Bot,
    key: UUID,
    incident: Incident,
    health: Health | None = None,
    *,
    lifetime_seconds: int = 300,
) -> None:
    if bot.approved_chat is None:
        raise ValueError("A private destination must be explicitly configured")
    now = time()
    with conn:
        inserted = conn.execute(
            """
            INSERT INTO notification_delivery(channel,id,kind,chat,state,ready_at,expires_at)
            VALUES(?,?,?,?,'queued',?,?) ON CONFLICT(channel,id) DO NOTHING
        """,
            (bot.channel, str(key), incident, bot.approved_chat, now, now + lifetime_seconds),
        ).rowcount
        if conn.execute(
            "SELECT kind,chat FROM notification_delivery WHERE channel=? AND id=?",
            (bot.channel, str(key)),
        ).fetchone() != (incident, bot.approved_chat):
            raise ValueError("Notification dedup key already has a different incident")
        if inserted and health is not None:
            conn.execute(
                "INSERT INTO notification_context (channel,id,health) VALUES(?,?,?)",
                (bot.channel, str(key), health),
            )


def dispatch_one(
    conn: sqlite3.Connection,
    bot: Bot,
    *,
    fallback: Bot | None = None,
    standby_for: Bot | None = None,
    security_selection: tuple[bool, bool, bool] = (False, False, False),
    detail_links: bool = False,
) -> str:
    if bot.approved_chat is None:
        raise ValueError("No approved delivery destination")
    if fallback is not None and (fallback.channel == bot.channel or fallback.approved_chat is None):
        raise ValueError("Fallback requires a different, explicitly approved channel")
    if standby_for and (
        fallback or standby_for.channel == bot.channel or not standby_for.approved_chat
    ):
        raise ValueError("Invalid standby")
    now = time()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            UPDATE notification_delivery SET state='unknown'
            WHERE channel=? AND state='sending' AND ready_at < ?
        """,
            (bot.channel, now - 60),
        )
        conn.execute(
            """
            UPDATE notification_delivery SET state='expired'
            WHERE channel=? AND state='queued' AND expires_at <= ?
        """,
            (bot.channel, now),
        )
        if conn.execute(
            "SELECT 1 FROM notification_cooldown WHERE channel=? AND until>?", (bot.channel, now)
        ).fetchone():
            return "idle"
        if conn.execute(
            """
            SELECT 1 FROM notification_delivery WHERE channel=? AND
            (state='sending' OR (state='sent' AND ready_at > ?)) LIMIT 1
        """,
            (bot.channel, now - 1),
        ).fetchone():
            return "idle"
        row = conn.execute(
            """
            UPDATE notification_delivery SET state='sending', attempts=attempts+1, ready_at=?
            WHERE rowid=(SELECT rowid FROM notification_delivery WHERE channel=? AND chat=?
            AND state='queued' AND ready_at <= ?
            AND (kind<>'SECURITY_LOGIN' OR ?)
            AND (kind<>'SECURITY_PASSWORD_CHANGED' OR ?)
            AND (kind<>'SECURITY_LOGIN_ANOMALY' OR ?)
            AND (? IS NULL OR EXISTS(
                SELECT 1 FROM notification_delivery AS origin
                WHERE origin.id=notification_delivery.id AND origin.channel=? AND origin.chat=?
                AND origin.state='failed' AND origin.kind=notification_delivery.kind
            )) ORDER BY CASE kind WHEN 'SECURITY_PASSWORD_CHANGED' THEN 0
                WHEN 'SECURITY_LOGIN_ANOMALY' THEN 1 WHEN 'SECURITY_LOGIN' THEN 2 ELSE 3 END,
                ready_at,id LIMIT 1)
            RETURNING id,kind,attempts,expires_at
        """,
            (
                now,
                bot.channel,
                bot.approved_chat,
                now,
                *security_selection,
                standby_for.channel if standby_for else None,
                standby_for.channel if standby_for else None,
                standby_for.approved_chat if standby_for else None,
            ),
        ).fetchone()
    if row is None:
        return "idle"
    key, kind, attempts, expires_at = row
    context = conn.execute(
        "SELECT health FROM notification_context WHERE channel=? AND id=?",
        (bot.channel, key),
    ).fetchone()
    receipt = None
    due = time()
    detail = uuid4() if detail_links else None
    cooldown = False
    use_fallback = False
    try:
        if due >= expires_at:
            with conn:
                conn.execute(
                    "UPDATE notification_delivery SET state='expired' "
                    "WHERE channel=? AND id=? AND state='sending'",
                    (bot.channel, key),
                )
            return "expired"
        receipt = bot.send(UUID(key), kind, context[0] if context else None, detail=detail)
        state = "sent"
    except RetryLater as error:
        state = "queued" if attempts < 3 else "failed"
        due += error.seconds
        cooldown = True
    except ProviderRejected as error:
        state = "failed" if 400 <= error.status < 500 else "unknown"
        use_fallback = error.status in (400, 403, 404) and not kind.startswith("SECURITY_")
    except (PayloadTooLong, PrivatePayload):
        state = "failed"
    except OSError:
        state = "unknown"
    with conn:
        if use_fallback and fallback is not None and time() < expires_at:
            inserted = conn.execute(
                """
                INSERT INTO notification_delivery(channel,id,kind,chat,state,ready_at,expires_at)
                VALUES(?,?,?,?,'queued',?,?) ON CONFLICT(channel,id) DO NOTHING
                """,
                (fallback.channel, key, kind, fallback.approved_chat, due, expires_at),
            ).rowcount
            if inserted and context is not None:
                conn.execute(
                    "INSERT INTO notification_context(channel,id,health) VALUES(?,?,?)",
                    (fallback.channel, key, context[0]),
                )
        if cooldown:
            conn.execute(
                """
                INSERT INTO notification_cooldown(channel,until) VALUES(?,?)
                ON CONFLICT(channel) DO UPDATE SET until=max(until,excluded.until)
            """,
                (bot.channel, due),
            )
        changed = conn.execute(
            """
            UPDATE notification_delivery SET state=?,receipt=?,ready_at=?
            WHERE channel=? AND id=? AND state='sending'
        """,
            (state, receipt, due, bot.channel, key),
        ).rowcount
        if changed and state == "sent" and detail is not None:
            conn.execute(
                "INSERT INTO notification_detail VALUES (?,?,?,?)",
                (bot.channel, key, str(detail), min(expires_at, due + 300)),
            )
    return state

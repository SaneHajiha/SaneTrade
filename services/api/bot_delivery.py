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
from uuid import UUID

from pydantic import SecretStr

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
METHODS = frozenset({"getMe", "getUpdates", "sendMessage"})


class RetryLater(OSError):
    def __init__(self, seconds: int) -> None:
        super().__init__("Provider rate limit")
        self.seconds = min(3600, max(1, seconds))


class ProviderRejected(OSError):
    def __init__(self, status: int) -> None:
        super().__init__("Provider rejected bot API request")
        self.status = status


def bot_http(host: str, path: str, payload: dict[str, int | str]) -> dict[str, Any]:
    try:
        with closing(http.client.HTTPSConnection(host, timeout=15)) as conn:
            conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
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
    transport: Callable[[str, str, dict[str, int | str]], dict[str, Any]] = bot_http

    def _invoke(self, method: str, arguments: dict[str, int | str]) -> Any:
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

    def send(self, key: UUID, incident: Incident, health: Health | None = None) -> int:
        if self.approved_chat is None:
            raise ValueError("A private destination must be explicitly configured")
        body = TEMPLATES[incident]
        if health is not None:
            body += "\nوضعیت هنگام ثبت گزارش: " + HEALTH_LABELS[health]
        receipt = self._invoke(
            "sendMessage",
            {
                "chat_id": self.approved_chat,
                "text": body + "\nشناسهٔ رخداد " + str(key),
            },
        )
        if not isinstance(receipt, dict) or type(receipt.get("message_id")) is not int:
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
    return conn


def enqueue(
    conn: sqlite3.Connection, bot: Bot, key: UUID, incident: Incident, health: Health | None = None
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
            (bot.channel, str(key), incident, bot.approved_chat, now, now + 300),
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


def dispatch_one(conn: sqlite3.Connection, bot: Bot) -> str:
    if bot.approved_chat is None:
        raise ValueError("No approved delivery destination")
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
            AND state='queued' AND ready_at <= ? ORDER BY ready_at,id LIMIT 1)
            RETURNING id,kind,attempts
        """,
            (now, bot.channel, bot.approved_chat, now),
        ).fetchone()
    if row is None:
        return "idle"
    key, kind, attempts = row
    context = conn.execute(
        "SELECT health FROM notification_context WHERE channel=? AND id=?",
        (bot.channel, key),
    ).fetchone()
    receipt = None
    due = time()
    cooldown = False
    try:
        receipt = bot.send(UUID(key), kind, context[0] if context else None)
        state = "sent"
    except RetryLater as error:
        state = "queued" if attempts < 3 else "failed"
        due += error.seconds
        cooldown = True
    except ProviderRejected as error:
        state = "failed" if 400 <= error.status < 500 else "unknown"
    except OSError:
        state = "unknown"
    with conn:
        if cooldown:
            conn.execute(
                """
                INSERT INTO notification_cooldown(channel,until) VALUES(?,?)
                ON CONFLICT(channel) DO UPDATE SET until=max(until,excluded.until)
            """,
                (bot.channel, due),
            )
        conn.execute(
            """
            UPDATE notification_delivery SET state=?,receipt=?,ready_at=?
            WHERE channel=? AND id=? AND state='sending'
        """,
            (state, receipt, due, bot.channel, key),
        )
    return state

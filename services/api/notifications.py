"""Restricted operational notifications with a mockable Bale transport."""

import http.client
import json
import os
import re
import stat
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import SecretStr

from packages.data.timebase import utc

type Incident = Literal[
    "CAPTURE_STALE",
    "DISK_HEADROOM_LOW",
    "CAPTURE_RESTORED",
    "MT5_DISCONNECTED",
    "TRANSFER_STALE",
    "CORE_STATUS_UNAVAILABLE",
    "DAILY_HEALTH",
    "WEEKLY_HEALTH",
    "MONTHLY_HEALTH",
    "CHART_IMAGE",
    "AI_ANALYSIS",
    "TRADE_REPORT",
    "MANUAL_TEXT",
    "TEST_REPORT",
    "TEST",
    "SECURITY_LOGIN",
    "SECURITY_LOGIN_ANOMALY",
    "SECURITY_PASSWORD_CHANGED",
]
TEMPLATES: dict[Incident, str] = {
    "CAPTURE_STALE": "دریافت دادهٔ بازار متوقف یا قدیمی شده است.",
    "DISK_HEADROOM_LOW": "فضای ذخیره‌سازی ضبط بازار کم است.",
    "CAPTURE_RESTORED": "دریافت دادهٔ بازار دوباره برقرار است.",
    "MT5_DISCONNECTED": "اتصال یا دسترسی خواندن MT5 برقرار نیست.",
    "TRANSFER_STALE": "آخرین تأیید انتقال داده به Core قدیمی است.",
    "CORE_STATUS_UNAVAILABLE": "سامانهٔ اعلان به وضعیت پایش Core دسترسی ندارد.",
    "DAILY_HEALTH": "گزارش روزانهٔ سلامت ضبط و انتقال SaneTrade",
    "WEEKLY_HEALTH": "گزارش هفتگی سلامت ضبط و انتقال SaneTrade",
    "MONTHLY_HEALTH": "گزارش ماهانه سلامت ضبط و انتقال SaneTrade",
    "CHART_IMAGE": "تصویر پژوهشی نمودار",
    "AI_ANALYSIS": "یادداشت پژوهشی هوش مصنوعی",
    "TRADE_REPORT": "خلاصهٔ پژوهشی معاملات مجازی",
    "MANUAL_TEXT": "پیام SaneTrade",
    "TEST_REPORT": (
        "گزارش آزمایشی SaneTrade\nاین گزارش برای آزمون تحویل است و اطلاعات معاملاتی ندارد."
    ),
    "SECURITY_LOGIN_ANOMALY": "چند تلاش ناموفق ورود ثبت شد. گزارش امنیت را در پنل بررسی کنید.",
    "SECURITY_LOGIN": "یک ورود موفق در SaneTrade ثبت شد. جزئیات را در پنل امنیت ببینید.",
    "SECURITY_PASSWORD_CHANGED": "یک تغییر رمز در SaneTrade ثبت شد. جزئیات را در پنل امنیت ببینید.",
    "TEST": "پیام آزمایشی SaneTrade برای تأیید مقصد خصوصی.",
}


def private_credential(path: Path) -> SecretStr:
    """Read an owner-provisioned Core secret without following symbolic links."""
    if not hasattr(os, "O_NOFOLLOW"):
        raise OSError("Private credentials require the Core filesystem")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise OSError("Credential requires a private regular file")
        raw = stream.read(1025).rstrip(b"\r\n")
    if not re.fullmatch(rb"[A-Za-z0-9._:-]{8,1024}", raw):
        raise OSError("Invalid private credential format")
    return SecretStr(raw.decode("ascii"))


def _bale_request(path: str, payload: dict[str, int | str]) -> dict[str, Any]:
    try:
        with closing(http.client.HTTPSConnection("tapi.bale.ai", timeout=40)) as conn:
            conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                body = response.read(64 * 1024 + 1)
                if response.status != 200 or len(body) > 64 * 1024:
                    raise OSError
        reply = json.loads(body)
        if not isinstance(reply, dict):
            raise ValueError
        return reply
    except (OSError, ValueError, http.client.HTTPException):
        # A timeout is ambiguous. Callers must never retry without reconciliation.
        raise OSError("Bale transport receipt unavailable") from None


@dataclass(frozen=True)
class Bale:
    credential: Callable[[], SecretStr]
    allowed_chat: int
    enabled: bool = False
    request: Callable[[str, dict[str, int | str]], dict[str, Any]] = _bale_request

    def _invoke(self, method: str, payload: dict[str, int | str]) -> dict[str, Any]:
        if not self.enabled:
            raise OSError("Bale transport is disabled")
        token = self.credential().get_secret_value()
        if not re.fullmatch(r"[A-Za-z0-9_-]+:[A-Za-z0-9_-]+", token):
            raise OSError("Invalid Bale credential")
        reply = self.request(f"/bot{token}/{method}", payload)
        if reply.get("ok") is not True:
            raise OSError("Bale did not acknowledge the request")
        return reply

    def send(self, message: UUID, incident: Incident, *, created: datetime, now: datetime) -> int:
        age = utc(now) - utc(created)
        if not timedelta(0) <= age <= timedelta(minutes=5) or self.allowed_chat == 0:
            raise ValueError("Notification is expired or has no allowed destination")
        text = f"{TEMPLATES[incident]}\nشناسه رخداد {message}"
        if len(text.encode("utf-16-le")) // 2 > 4096:
            raise ValueError("Notification exceeds the provider limit")
        reply = self._invoke("sendMessage", {"chat_id": self.allowed_chat, "text": text})
        result = reply.get("result")
        receipt = result.get("message_id") if isinstance(result, dict) else None
        if type(receipt) is not int or receipt < 1:
            raise OSError("Bale delivery receipt unavailable")
        return receipt

    def poll(self, offset: int) -> tuple[int, tuple[int, ...]]:
        """Return allowed receipt IDs only. Inbound text has no capability."""
        if offset < 0:
            raise ValueError("Invalid polling cursor")
        reply = self._invoke("getUpdates", {"offset": offset, "timeout": 25, "limit": 20})
        updates = reply.get("result")
        if not isinstance(updates, list) or len(updates) > 20:
            raise OSError("Invalid Bale polling envelope")
        accepted: list[int] = []
        cursor = offset
        for update in updates:
            number = update.get("update_id") if isinstance(update, dict) else None
            if type(number) is not int or number < offset:
                raise OSError("Invalid Bale polling sequence")
            cursor = max(cursor, number + 1)
            message = update.get("message")
            chat = message.get("chat") if isinstance(message, dict) else None
            if isinstance(chat, dict) and chat.get("id") == self.allowed_chat:
                accepted.append(number)
        return cursor, tuple(sorted(set(accepted)))

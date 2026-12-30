"""Drain a private operational queue after explicit operator and owner opt-in."""

import argparse
import json
import os
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from sqlalchemy import Engine

from services.api.bot_delivery import Bot, Channel, dispatch_one, enqueue, open_queue
from services.api.capture_status import CaptureStatus, read_capture_status
from services.api.db import connect
from services.api.notification_center import (
    ChannelPreferences,
    DeliveryRecord,
    HistoryProjection,
    PrivateDetail,
    load_preferences,
)
from services.api.notification_security import SecurityKind, recent_security
from services.api.notifications import Incident
from services.api.recipient_dispatch import fan_out, poll, send_one
from services.api.settings import Settings

TEHRAN = ZoneInfo("Asia/Tehran")


def active_incidents(prefs: ChannelPreferences, capture: CaptureStatus) -> set[Incident]:
    reasons = set(capture.reasons)
    active: set[Incident] = set()
    if prefs.mt5_disconnect and reasons & {"disconnected", "permission_blocked"}:
        active.add("MT5_DISCONNECTED")
    if prefs.recorder_stale and "capture_stale" in reasons:
        active.add("CAPTURE_STALE")
    if prefs.transfer_failure and "transfer_stale" in reasons:
        active.add("TRANSFER_STALE")
    if prefs.disk_low and "disk_headroom_low" in reasons:
        active.add("DISK_HEADROOM_LOW")
    if prefs.core_failure and capture.status == "unavailable":
        active.add("CORE_STATUS_UNAVAILABLE")
    return active


def scheduled(prefs: ChannelPreferences, now: datetime) -> list[tuple[Incident, UUID]]:
    local = now.astimezone(TEHRAN)
    weekly = prefs.weekly_health
    schedules: dict[Incident, str | None] = {
        "DAILY_HEALTH": prefs.daily_health_tehran,
        "WEEKLY_HEALTH": weekly.tehran_time
        if weekly and local.weekday() == weekly.weekday
        else None,
    }
    due = []
    for kind, at in schedules.items():
        if at is None:
            continue
        hour, minute = map(int, at.split(":"))
        start = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if timedelta(0) <= local - start < timedelta(minutes=5):
            due.append((kind, uuid5(NAMESPACE_URL, f"sanetrade/{kind}/{start.isoformat()}")))
    return due


def tick(
    conn: sqlite3.Connection,
    bot: Bot,
    prefs: ChannelPreferences,
    capture: CaptureStatus,
    now: datetime,
    fallback: Bot | None = None,
    security_events: tuple[tuple[UUID, SecurityKind], ...] = (),
    security_enabled: bool = False,
    detail_links: bool = False,
) -> str:
    if not prefs.fallback_to_other:
        fallback = None
    if not prefs.enabled:
        return "disabled"
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notification_active (
            channel TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
            PRIMARY KEY (channel, kind)
        )
    """)
    active = active_incidents(prefs, capture)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for kind, key in conn.execute(
            "SELECT kind,id FROM notification_active WHERE channel=?", (bot.channel,)
        ).fetchall():
            if kind in active:
                continue
            if fallback:
                conn.execute(
                    "UPDATE notification_delivery SET state='expired' "
                    "WHERE channel=? AND id=? AND state='queued'",
                    (fallback.channel, key),
                )
            conn.execute(
                "DELETE FROM notification_active WHERE channel=? AND kind=?", (bot.channel, kind)
            )
            conn.execute(
                """
                UPDATE notification_delivery SET state='expired'
                WHERE channel=? AND id=? AND state='queued'
            """,
                (bot.channel, key),
            )
        for kind in sorted(active):
            conn.execute(
                """
                INSERT INTO notification_active(channel, kind, id) VALUES(?,?,?)
                ON CONFLICT(channel, kind) DO NOTHING
            """,
                (bot.channel, kind, str(uuid4())),
            )
        keys = dict(
            conn.execute("SELECT kind,id FROM notification_active WHERE channel=?", (bot.channel,))
        )
    for kind in sorted(active):
        enqueue(conn, bot, UUID(keys[kind]), kind)
    for kind, key in scheduled(prefs, now):
        enqueue(conn, bot, key, kind, capture.status)
    choices = (
        security_enabled and prefs.security_login,
        security_enabled and prefs.security_password_changed,
        security_enabled and prefs.security_login_anomaly,
    )
    for key, security_kind in security_events:
        selected = dict(
            zip(
                ("SECURITY_LOGIN", "SECURITY_PASSWORD_CHANGED", "SECURITY_LOGIN_ANOMALY"),
                choices,
                strict=True,
            )
        )[security_kind]
        if selected:
            enqueue(conn, bot, key, security_kind, lifetime_seconds=86400)
    quiet = prefs.quiet_hours
    if quiet is not None:
        current = now.astimezone(TEHRAN).strftime("%H:%M")
        if quiet.contains(current):
            return "quiet"
    primary = dispatch_one(
        conn, bot, fallback=fallback, security_selection=choices, detail_links=detail_links
    )
    if fallback:
        dispatch_one(conn, fallback, standby_for=bot, detail_links=detail_links)
    return primary


def write_history(conn: sqlite3.Connection, path: Path) -> None:
    rows = conn.execute("""
        SELECT channel,kind,state,attempts FROM notification_delivery
        ORDER BY rowid DESC LIMIT 100
    """)
    now = datetime.now(UTC).timestamp()
    with conn:
        conn.execute("DELETE FROM notification_detail WHERE expires_at <= ?", (now,))
    details = conn.execute(
        """
        SELECT d.channel,d.kind,d.state,d.attempts,l.id,l.expires_at
        FROM notification_detail AS l JOIN notification_delivery AS d
        ON d.channel=l.channel AND d.id=l.delivery_id
        WHERE l.expires_at > ? AND d.state='sent'
        ORDER BY l.expires_at DESC LIMIT 100
    """,
        (now,),
    )
    payload = HistoryProjection(
        details=[
            PrivateDetail(
                channel=channel,
                incident=kind,
                state=state,
                attempts=attempts,
                detail_id=identifier,
                expires_at=datetime.fromtimestamp(expires_at, UTC),
            )
            for channel, kind, state, attempts, identifier, expires_at in details
        ],
        records=[
            DeliveryRecord(channel=channel, incident=kind, state=state, attempts=attempts)
            for channel, kind, state, attempts in rows
        ],
    )
    pending = path.with_name(f".{path.name}.{uuid4().hex}")
    try:
        with pending.open("x", encoding="utf-8") as stream:
            stream.write(payload.model_dump_json())
        if os.name == "posix":
            pending.chmod(0o640)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def load_bot(path: Path, channel: Channel) -> Bot:
    try:
        if (
            path.is_symlink()
            or not path.is_file()
            or os.name == "posix"
            and path.stat().st_mode & 0o077
        ):
            raise ValueError
        with path.open(encoding="utf-8") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError
        data = json.loads(raw)
        if data["provider"] != channel or type(data["approved_chat"]) is not int:
            raise ValueError
        return Bot(channel, SecretStr(data["token"]), data["approved_chat"])
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("Invalid private bot configuration") from None


def channel_tick(
    database: Engine,
    private: Path,
    queue: Path,
    channel: Channel,
    selection: ChannelPreferences,
    capture: CaptureStatus,
    now: datetime,
    automatic: bool = True,
    security_enabled: bool = False,
    detail_links: bool = False,
) -> None:
    try:
        bot = load_bot(private / f"{channel}.json", channel)
    except ValueError:
        print(f"{channel}: private configuration unavailable", flush=True)
        return
    try:
        poll(database, bot)
    except (OSError, ValueError):
        print(f"{channel}: invitation provider unavailable", flush=True)
    if automatic and selection.enabled:
        fallback = None
        if selection.fallback_to_other:
            secondary: Channel = "telegram" if channel == "bale" else "bale"
            try:
                fallback = load_bot(private / f"{secondary}.json", secondary)
            except ValueError:
                print("Standby destination unavailable", flush=True)
        with closing(open_queue(queue)) as delivery:
            events = (
                recent_security(database, now)
                if security_enabled
                and selection.enabled
                and (
                    selection.security_login
                    or selection.security_password_changed
                    or selection.security_login_anomaly
                )
                else ()
            )
            tick(
                delivery,
                bot,
                selection,
                capture,
                now,
                fallback,
                events,
                security_enabled,
                detail_links,
            )
    if automatic:
        fan_out(database, bot, capture, now)
    for _ in range(10):
        if not send_one(database, bot, automatic=automatic):
            break
        sleep(0.1)


@contextmanager
def dispatcher_lease(private: Path) -> Iterator[None]:
    # Preview and Production share the same private token/queue mount.
    # Keep a dedicated SQLite lock so neither delivery database is locked by this guard.
    lock = private / "dispatcher-lock.sqlite3"
    if lock.is_symlink():
        raise SystemExit("Private dispatcher lock required")
    with closing(sqlite3.connect(lock, isolation_level=None, timeout=0)) as connection:
        try:
            connection.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise SystemExit(
                    "A notification dispatcher already owns the shared queue"
                ) from None
            raise
        yield


def _process(
    settings: Settings,
    private: Path,
    queue: Path,
    history: Path,
    interval: int,
) -> None:
    database = connect(settings)
    if database is None:
        raise SystemExit("Notification preferences database is unavailable")
    try:
        while True:
            with database.connect() as conn:
                prefs = load_preferences(conn)
            now = datetime.now(UTC)
            capture = read_capture_status(settings.capture_status_file, now)
            channels: tuple[Channel, ...] = ("bale", "telegram")
            with ThreadPoolExecutor(max_workers=2) as pool:
                work = [
                    pool.submit(
                        channel_tick,
                        database,
                        private,
                        queue,
                        channel,
                        getattr(prefs, channel),
                        capture,
                        now,
                        settings.notification_automatic_enabled,
                        settings.notification_security_events_enabled,
                        settings.notification_detail_links_enabled,
                    )
                    for channel in channels
                ]
                for completed in work:
                    completed.result()
            with closing(open_queue(queue)) as delivery:
                write_history(delivery, history)
            if not interval:
                return
            sleep(interval)
    finally:
        database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-directory", type=Path, required=True)
    parser.add_argument("--history", type=Path, required=True)
    parser.add_argument("--interval", type=int, default=0, choices=(0, 30))
    args = parser.parse_args()
    settings = Settings()
    if not settings.notification_activation_enabled:
        return
    private = args.private_directory
    queue = private / "operational-delivery.sqlite3"
    if (
        private.is_symlink()
        or queue.is_symlink()
        or (os.name == "posix" and private.stat().st_mode & 0o077)
    ):
        raise SystemExit("Private notification directory required")
    if os.name == "posix":
        os.umask(0o077)
    with dispatcher_lease(private):
        _process(settings, private, queue, args.history, args.interval)


if __name__ == "__main__":
    main()

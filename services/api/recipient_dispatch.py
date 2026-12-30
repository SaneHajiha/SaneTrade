"""Poll only private invite commands and dispatch approved recipient events."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, Engine, text

from services.api.audit import append_event
from services.api.bot_delivery import (
    Bot,
    Channel,
    Health,
    PayloadTooLong,
    PrivatePayload,
    ProviderRejected,
    RetryLater,
)
from services.api.capture_status import CaptureStatus
from services.api.notification_recipients import (
    PUBLICATION_TOPICS,
    RecipientDraft,
    Topic,
    invitation_digest,
    queue_event,
    recipient_lock,
)
from services.api.notifications import Incident

TEHRAN = ZoneInfo("Asia/Tehran")
INCIDENTS: dict[Incident, set[str]] = {
    "CAPTURE_STALE": {"capture_stale"},
    "MT5_DISCONNECTED": {"disconnected", "permission_blocked"},
    "TRANSFER_STALE": {"transfer_stale"},
    "DISK_HEADROOM_LOW": {"disk_headroom_low"},
    "CORE_STATUS_UNAVAILABLE": {"unavailable"},
}
TOPICS: dict[Incident, Topic] = {
    **dict.fromkeys(INCIDENTS, "technical"),
    "DAILY_HEALTH": "daily_report",
    "WEEKLY_HEALTH": "weekly_report",
    "MONTHLY_HEALTH": "monthly_report",
    **PUBLICATION_TOPICS,
}


def poll(engine: Engine, bot: Bot) -> None:
    with engine.begin() as conn:
        if not conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:channel, 10011))"),
            {"channel": bot.channel},
        ):
            return
        if not conn.scalar(
            text("""
            SELECT EXISTS (SELECT 1 FROM notification_invitation
                WHERE channel=:channel AND expires_at>clock_timestamp())
        """),
            {"channel": bot.channel},
        ):
            return
        previous = (
            conn.scalar(
                text("""
                SELECT next_offset FROM notification_bot_cursor
                WHERE channel=:channel AND last_seen > clock_timestamp()-interval '6 days'
            """),
                {"channel": bot.channel},
            )
            or 0
        )
        offset, invitations = bot.poll_invitations(previous)
        for code, chat in invitations:
            _claim_invite(conn, bot.channel, code, chat, bot.approved_chat)
        # Discover once per new invitation. A missing username must not block manual claims.
        params = {"channel": bot.channel}
        name = None
        if conn.scalar(
            text("""
            SELECT EXISTS (SELECT 1 FROM notification_invitation WHERE channel=:channel
                AND expires_at>clock_timestamp() AND polled_at IS NULL)
            """),
            params,
        ):
            try:
                name = bot.public_username()
            except (OSError, ValueError):
                pass
        conn.execute(
            text("""
                UPDATE notification_invitation SET polled_at=clock_timestamp(),
                    bot_username=COALESCE(:name,bot_username)
                WHERE channel=:channel AND expires_at>clock_timestamp()
                AND (polled_at IS NULL OR polled_at<clock_timestamp()-interval '30 seconds')
                AND expires_at <= transaction_timestamp()+interval '20 minutes'
            """),
            {**params, "name": name},
        )
        if offset != previous:
            conn.execute(
                text("""
            INSERT INTO notification_bot_cursor(channel,next_offset) VALUES(:channel,:offset)
            ON CONFLICT(channel) DO UPDATE SET next_offset=EXCLUDED.next_offset,
                last_seen=clock_timestamp()
            """),
                {"channel": bot.channel, "offset": offset},
            )


def _claim_invite(
    conn: Connection, channel: Channel, code: str, chat: int, owner: int | None = None
) -> None:
    params = {"digest": invitation_digest(code), "channel": channel}
    key = conn.scalar(
        text("""
        SELECT recipient_id FROM notification_invitation
        WHERE digest=:digest AND channel=:channel AND expires_at>clock_timestamp()
    """),
        params,
    )
    if key is None:
        return
    recipient_lock(conn, key)
    if not conn.scalar(
        text("""
        SELECT EXISTS (SELECT 1 FROM notification_invitation
        WHERE digest=:digest AND channel=:channel AND expires_at>clock_timestamp())
    """),
        params,
    ):
        return
    if chat == owner:
        conn.execute(
            text("""
            UPDATE notification_invitation SET feedback='owner'
            WHERE digest=:digest AND channel=:channel
        """),
            params,
        )
        return
    linked = conn.scalar(
        text("""
        INSERT INTO notification_recipient_link(id,recipient_id,channel,chat)
        VALUES (:link,:id,:channel,:chat) ON CONFLICT DO NOTHING
        RETURNING id
    """),
        {"link": uuid4(), "id": key, "channel": channel, "chat": chat},
    )
    if not linked:
        conn.execute(
            text("""
            UPDATE notification_invitation SET feedback='already_linked'
            WHERE digest=:digest AND channel=:channel
        """),
            params,
        )
    else:
        conn.execute(
            text("""
            DELETE FROM notification_invitation WHERE digest=:digest AND channel=:channel
        """),
            params,
        )
        append_event(
            conn, "workspace.notification.recipient.linked", {"id": str(key), "channel": channel}
        )


def _permitted(profile: RecipientDraft, kind: Incident, channel: Channel) -> bool:
    if kind in ("TEST", "TEST_REPORT"):
        return True
    if kind == "MANUAL_TEXT":
        return profile.access == "receiver"
    topic = TOPICS.get(kind)
    if kind in PUBLICATION_TOPICS and profile.access == "technical_only":
        return False
    if topic is None:
        return False
    options: set[Topic] = {"technical", "health"} if topic == "technical" else {topic}
    return any(
        profile.topic_channels.get(value, "both") in ("both", channel)
        for value in options & profile.topics
    )


def _due(profile: RecipientDraft, now: datetime, channel: Channel) -> list[tuple[Incident, UUID]]:
    local = now.astimezone(TEHRAN)
    week, month = profile.weekly, profile.monthly
    options: dict[Incident, str | None] = {
        "DAILY_HEALTH": profile.daily_tehran,
        "WEEKLY_HEALTH": week.tehran_time if week and local.weekday() == week.weekday else None,
        "MONTHLY_HEALTH": month.tehran_time if month and local.day == month.day else None,
    }
    results = []
    for kind, hour_minute in options.items():
        if hour_minute is None or not _permitted(profile, kind, channel):
            continue
        hour, minute = map(int, hour_minute.split(":"))
        start = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if timedelta(0) <= local - start < timedelta(minutes=5):
            results.append(
                (kind, uuid5(NAMESPACE_URL, f"recipient/{kind}/{start.date().isoformat()}"))
            )
    return results


def fan_out(engine: Engine, bot: Bot, capture: CaptureStatus, now: datetime) -> None:
    conditions = set(capture.reasons) | {capture.status}
    active = {kind for kind, when in INCIDENTS.items() if when & conditions}
    with engine.begin() as conn:
        if not conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:channel, 10012))"),
            {"channel": bot.channel},
        ):
            return
        for row in (
            conn.execute(
                text("""
            SELECT kind,event_key FROM notification_recipient_incident WHERE channel=:channel
        """),
                {"channel": bot.channel},
            )
            .mappings()
            .all()
        ):
            if row["kind"] not in active:
                conn.execute(
                    text("""
                    DELETE FROM notification_recipient_incident
                    WHERE channel=:channel AND kind=:kind
                """),
                    {"channel": bot.channel, "kind": row["kind"]},
                )
                conn.execute(
                    text("""
                    UPDATE notification_recipient_event SET state='expired'
                    WHERE channel=:channel AND event_key=:key AND state='queued'
                """),
                    {"channel": bot.channel, "key": row["event_key"]},
                )
        for kind in sorted(active):
            conn.execute(
                text("""
                INSERT INTO notification_recipient_incident(channel,kind,event_key)
                VALUES (:channel,:kind,:key) ON CONFLICT(channel,kind) DO NOTHING
            """),
                {"channel": bot.channel, "kind": kind, "key": uuid4()},
            )
        events = [
            (cast(Incident, row.kind), row.event_key)
            for row in conn.execute(
                text("""
                SELECT kind,event_key FROM notification_recipient_incident WHERE channel=:channel
            """),
                {"channel": bot.channel},
            )
        ]
        targets = conn.execute(
            text("""
            SELECT r.id,r.name,r.profile,l.id AS link FROM notification_recipient r
            JOIN notification_recipient_link l ON l.recipient_id=r.id
            WHERE l.channel=:channel AND l.approved AND r.enabled
              AND r.deleted_at IS NULL AND l.chat<>:reserved
        """),
            {"channel": bot.channel, "reserved": bot.approved_chat},
        ).all()
        for target in targets:
            profile = RecipientDraft.model_validate({**target.profile, "name": target.name})
            due = [
                (kind, key) for kind, key in events if _permitted(profile, kind, bot.channel)
            ] + _due(profile, now, bot.channel)
            for kind, key in due:
                queue_event(
                    conn,
                    recipient=target.id,
                    link=target.link,
                    channel=bot.channel,
                    event=key,
                    kind=kind,
                    health=capture.status,
                )


def send_one(
    engine: Engine, bot: Bot, *, automatic: bool = True, now: datetime | None = None
) -> bool:
    minute = (now or datetime.now(UTC)).astimezone(TEHRAN).strftime("%H:%M")
    channel = {"channel": bot.channel}
    with engine.begin() as conn:
        if not conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:channel, 10013))"), channel
        ):
            return False
        conn.execute(
            text("""
            UPDATE notification_recipient_event SET state='unknown'
            WHERE channel=:channel AND state='sending'
              AND ready_at < clock_timestamp()-interval '1 minute'
        """),
            channel,
        )
        conn.execute(
            text("""
            UPDATE notification_recipient_event SET state='expired'
            WHERE channel=:channel AND state='queued' AND expires_at<=clock_timestamp()
        """),
            channel,
        )
        if conn.scalar(
            text("""
            SELECT EXISTS (SELECT 1 FROM notification_recipient_cooldown
                WHERE channel=:channel AND until>clock_timestamp())
               OR EXISTS (SELECT 1 FROM notification_recipient_event
                WHERE channel=:channel AND state='sending')
        """),
            channel,
        ):
            return False
        event = conn.execute(
            text("""
            UPDATE notification_recipient_event SET state='sending',attempts=attempts+1,
                ready_at=clock_timestamp()
            WHERE id=(SELECT candidate.id FROM notification_recipient_event candidate
                JOIN notification_recipient r ON r.id=candidate.recipient_id
                CROSS JOIN LATERAL (
                    SELECT r.profile->'quiet_hours'->>'starts' AS start_time,
                           r.profile->'quiet_hours'->>'ends' AS end_time
                ) quiet
                WHERE candidate.channel=:channel AND candidate.state='queued'
                  AND candidate.ready_at<=clock_timestamp()
                  AND (:automatic OR candidate.kind IN ('TEST','TEST_REPORT','MANUAL_TEXT',
                                                        'CHART_IMAGE','AI_ANALYSIS','TRADE_REPORT'))
                  AND NOT COALESCE(CASE WHEN quiet.start_time<quiet.end_time
                    THEN quiet.start_time<=:local_time AND :local_time<quiet.end_time
                    ELSE :local_time>=quiet.start_time OR :local_time<quiet.end_time END, false)
                ORDER BY CASE WHEN candidate.kind IN ('DISK_HEADROOM_LOW','CAPTURE_STALE',
                    'MT5_DISCONNECTED') THEN 0 ELSE 1 END, candidate.ready_at,candidate.id
                LIMIT 1 FOR UPDATE OF candidate SKIP LOCKED)
            RETURNING id,recipient_id,link_id,kind,health,attempts,event_key
        """),
            {**channel, "automatic": automatic, "local_time": minute},
        ).one_or_none()
    if event is None:
        return False
    with engine.begin() as conn:
        recipient_lock(conn, event.recipient_id)
        target = conn.execute(
            text("""
            SELECT l.chat,r.name,r.profile FROM notification_recipient r
            JOIN notification_recipient_link l ON l.recipient_id=r.id
            JOIN notification_recipient_event e ON e.link_id=l.id
            WHERE r.id=:id AND l.id=:link AND l.approved AND r.enabled AND r.deleted_at IS NULL
              AND e.id=:event AND e.state='sending' AND e.expires_at>clock_timestamp()
        """),
            {"id": event.recipient_id, "link": event.link_id, "event": event.id},
        ).one_or_none()
        kind = cast(Incident, event.kind)
        publication = None
        has_publication = kind in PUBLICATION_TOPICS or kind == "MANUAL_TEXT"
        if has_publication:
            publication = conn.execute(
                text("""
                SELECT content,image FROM notification_recipient_publication WHERE id=:key
            """),
                {"key": event.event_key},
            ).one_or_none()
        state = "expired"
        delay = 0
        if target:
            profile = RecipientDraft.model_validate({**target.profile, "name": target.name})
            if profile.quiet_hours is not None and profile.quiet_hours.contains(minute):
                conn.execute(
                    text("""
                    UPDATE notification_recipient_event SET state='queued',attempts=attempts-1
                    WHERE id=:id AND state='sending'
                    """),
                    {"id": event.id},
                )
                return False
        if (
            target
            and target.chat != bot.approved_chat
            and (not has_publication or publication is not None)
            and _permitted(profile, kind, bot.channel)
        ):
            try:
                replace(bot, approved_chat=target.chat).send(
                    event.id,
                    kind,
                    cast(Health | None, event.health),
                    content=publication.content if publication else None,
                    image=publication.image if publication else None,
                )
                state = "sent"
            except RetryLater as error:
                state = "queued" if event.attempts < 3 else "failed"
                delay = error.seconds
                conn.execute(
                    text("""
                    INSERT INTO notification_recipient_cooldown(channel,until)
                    VALUES(:channel,clock_timestamp()+make_interval(secs=>:delay))
                    ON CONFLICT(channel) DO UPDATE SET until=GREATEST(
                        notification_recipient_cooldown.until,EXCLUDED.until)
                """),
                    {**channel, "delay": delay},
                )
            except ProviderRejected as error:
                state = "failed" if 400 <= error.status < 500 else "unknown"
            except (PayloadTooLong, PrivatePayload):
                state = "failed"
            except (OSError, ValueError):
                state = "unknown"
        conn.execute(
            text("""
            UPDATE notification_recipient_event SET state=:state,
                ready_at=clock_timestamp()+make_interval(secs=>:delay)
            WHERE id=:id AND state='sending'
        """),
            {"id": event.id, "state": state, "delay": delay},
        )
    return True

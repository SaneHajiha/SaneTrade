"""Owner-only recipient administration. Provider identifiers stay inside the worker."""

import base64
import binascii
import hashlib
import re
import secrets
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from packages.data.content_policy import private_content
from services.api.audit import append_event
from services.api.bot_delivery import Channel
from services.api.notification_center import (
    DeliveryHistory,
    DeliveryRecord,
    QuietHours,
    WeeklyHealth,
    _owner,
)
from services.api.notifications import Incident

router = APIRouter(prefix="/v1/workspace/notifications/recipients")

type Topic = Literal[
    "buy_signal",
    "sell_signal",
    "chart_image",
    "ai_analysis",
    "trade_report",
    "daily_report",
    "weekly_report",
    "monthly_report",
    "sl_alert",
    "tp_alert",
    "technical",
    "health",
]


class MonthlyHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: int = Field(ge=1, le=28)
    tehran_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class RecipientDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    enabled: bool = False
    access: Literal["receiver", "technical_only"] = "receiver"
    topics: set[Topic] = Field(default_factory=set, max_length=12)
    topic_channels: dict[Topic, Literal["bale", "telegram", "both"]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    quiet_hours: QuietHours | None = Field(default=None, exclude_if=lambda value: value is None)
    daily_tehran: str | None = Field(default=None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    weekly: WeeklyHealth | None = None
    monthly: MonthlyHealth | None = None


class InviteStatus(BaseModel):
    expires_at: datetime
    bot_username: str | None
    polled_at: datetime | None
    feedback: Literal["owner", "already_linked"] | None


class Recipient(RecipientDraft):
    invitations: dict[Channel, InviteStatus] = Field(default_factory=dict)
    pending_links: dict[Channel, UUID] = Field(default_factory=dict)
    id: UUID
    channels: dict[Channel, Literal["invited", "pending", "approved"]]


class Invitation(BaseModel):
    command: str
    expires_at: datetime


class TestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_key: UUID
    confirmed: Literal[True]


def default_channels() -> set[Channel]:
    return {"bale", "telegram"}


class Publication(TestRequest):
    kind: Literal[
        "TEST", "TEST_REPORT", "MANUAL_TEXT", "CHART_IMAGE", "AI_ANALYSIS", "TRADE_REPORT"
    ]
    content: str = Field(max_length=400)
    png: str | None = Field(default=None, max_length=56000, repr=False)
    recipients: set[UUID] | None = Field(default=None, min_length=1, max_length=200)
    channels: set[Channel] = Field(default_factory=default_channels, min_length=1)


class BatchDelivery(DeliveryRecord):
    recipient_id: UUID
    recipient_name: str


class DeliveryBatch(BaseModel):
    event_key: UUID
    records: list[BatchDelivery]


PUBLICATION_TOPICS: dict[Incident, Topic] = {
    "CHART_IMAGE": "chart_image",
    "AI_ANALYSIS": "ai_analysis",
    "TRADE_REPORT": "trade_report",
}


def chart_image(encoded: str) -> bytes:
    """Accept bounded PNGs with pixel chunks only, without carrying image metadata."""
    data = base64.b64decode(encoded, validate=True)
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 42000:
        raise ValueError("Invalid PNG")
    offset = 8
    found: set[bytes] = set()
    while offset + 12 <= len(data):
        length = int.from_bytes(data[offset : offset + 4])
        end = offset + 8 + length
        kind = data[offset + 4 : offset + 8]
        if end + 4 > len(data) or kind not in {
            b"IHDR",
            b"PLTE",
            b"IDAT",
            b"IEND",
            b"tRNS",
            b"sRGB",
        }:
            raise ValueError("Invalid PNG chunk")
        if binascii.crc32(data[offset + 4 : end]) != int.from_bytes(data[end : end + 4]):
            raise ValueError("Invalid PNG checksum")
        if not found:
            width = int.from_bytes(data[offset + 8 : offset + 12])
            height = int.from_bytes(data[offset + 12 : offset + 16])
            if kind != b"IHDR" or length != 13 or not (1 <= width <= 2400 and 1 <= height <= 2400):
                raise ValueError("Invalid image dimensions")
        if kind == b"IEND":
            if length != 0 or end + 4 != len(data) or b"IDAT" not in found:
                raise ValueError("Incomplete PNG")
            return data
        found.add(kind)
        offset = end + 4
    raise ValueError("Incomplete PNG")


def invitation_digest(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def recipient_lock(conn: Connection, key: UUID) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 10010))"), {"key": str(key)}
    )


def _records(conn: Connection, key: UUID | None = None) -> list[Recipient]:
    records = conn.execute(
        text("""
            SELECT r.*, COALESCE((
              SELECT jsonb_object_agg(channel,status) FROM (
                SELECT l.channel, CASE WHEN l.approved THEN 'approved' ELSE 'pending' END AS status
                FROM notification_recipient_link l WHERE l.recipient_id=r.id
                UNION ALL
                SELECT i.channel,'invited' FROM notification_invitation i
                WHERE i.recipient_id=r.id AND i.expires_at>clock_timestamp()
              ) states
            ), '{}'::jsonb) AS channels,
            COALESCE((
              SELECT jsonb_object_agg(i.channel, jsonb_build_object(
                'expires_at', i.expires_at, 'bot_username', i.bot_username,
                'polled_at', i.polled_at, 'feedback', i.feedback))
              FROM notification_invitation i WHERE i.recipient_id=r.id
            ), '{}'::jsonb) AS invitations,
            COALESCE((
              SELECT jsonb_object_agg(l.channel, l.id)
              FROM notification_recipient_link l WHERE l.recipient_id=r.id AND NOT l.approved
            ), '{}'::jsonb) AS pending_links
            FROM notification_recipient r
            WHERE r.deleted_at IS NULL AND (CAST(:id AS uuid) IS NULL OR r.id=:id)
            ORDER BY lower(r.name),r.id
        """),
        {"id": key},
    ).mappings()
    return [
        Recipient.model_validate(
            {
                **item["profile"],
                "name": item["name"],
                "description": item["description"],
                "id": item["id"],
                "enabled": item["enabled"],
                "channels": item["channels"],
                "invitations": item["invitations"],
                "pending_links": item["pending_links"],
            }
        )
        for item in records
    ]


def _find(conn: Connection, key: UUID) -> Recipient:
    found = _records(conn, key)
    if not found:
        raise HTTPException(404, "recipient_missing")
    return found[0]


def _store(conn: Connection, key: UUID, body: RecipientDraft) -> Recipient:
    conn.execute(
        text("""
            INSERT INTO notification_recipient(id,name,description,enabled,profile)
            VALUES (:id,:name,:description,:enabled,CAST(:profile AS jsonb))
            ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name,description=EXCLUDED.description,
                enabled=EXCLUDED.enabled,profile=EXCLUDED.profile
        """),
        {
            "id": key,
            "name": body.name,
            "description": body.description,
            "enabled": body.enabled,
            "profile": body.model_dump_json(exclude={"name", "description", "enabled"}),
        },
    )
    append_event(conn, "workspace.notification.recipient.save", {"id": str(key)})
    return _find(conn, key)


@router.get("", response_model=list[Recipient])
def recipients(request: Request) -> list[Recipient]:
    with _owner(request).connect() as conn:
        return _records(conn)


@router.post("", response_model=Recipient, status_code=201)
def create_recipient(request: Request, body: RecipientDraft) -> Recipient:
    with _owner(request).begin() as conn:
        return _store(conn, uuid4(), body.model_copy(update={"enabled": False}))


@router.put("/{key}", response_model=Recipient)
def update_recipient(request: Request, key: UUID, body: RecipientDraft) -> Recipient:
    with _owner(request).begin() as conn:
        recipient_lock(conn, key)
        _find(conn, key)
        if not body.enabled:
            conn.execute(
                text("""
                UPDATE notification_recipient_event SET state='expired'
                WHERE recipient_id=:id AND state='queued'
            """),
                {"id": key},
            )
        return _store(conn, key, body)


@router.post("/{key}/{channel}/invite", response_model=Invitation)
def invite(request: Request, key: UUID, channel: Channel) -> Invitation:
    code = secrets.token_hex(18)
    with _owner(request).begin() as conn:
        recipient_lock(conn, key)
        target = _find(conn, key)
        if target.channels.get(channel) not in (None, "invited"):
            raise HTTPException(409, "recipient_channel_already_linked")
        expires = conn.execute(
            text("""
                INSERT INTO notification_invitation(digest,recipient_id,channel,expires_at)
                VALUES (:digest,:id,:channel,clock_timestamp()+interval '20 minutes')
                ON CONFLICT(recipient_id,channel) DO UPDATE SET
                    digest=EXCLUDED.digest,expires_at=EXCLUDED.expires_at,
                    bot_username=NULL,polled_at=NULL,feedback=NULL
                RETURNING expires_at
            """),
            {"digest": invitation_digest(code), "id": key, "channel": channel},
        ).scalar_one()
        append_event(
            conn, "workspace.notification.recipient.invite", {"id": str(key), "channel": channel}
        )
    return Invitation(command=f"/start {code}", expires_at=expires)


@router.post("/{key}/{channel}/approve", response_model=Recipient)
def approve(
    request: Request, key: UUID, channel: Channel, activate_link: UUID | None = None
) -> Recipient:
    with _owner(request).begin() as conn:
        recipient_lock(conn, key)
        current = _find(conn, key)
        if current.channels.get(channel) != "pending" or (
            activate_link is not None and current.pending_links.get(channel) != activate_link
        ):
            raise HTTPException(409, "recipient_channel_not_pending")
        conn.execute(
            text("""
            UPDATE notification_recipient_link SET approved=true
            WHERE recipient_id=:id AND channel=:channel
        """),
            {"id": key, "channel": channel},
        )
        if activate_link is not None:
            conn.execute(
                text("UPDATE notification_recipient SET enabled=true WHERE id=:key"), {"key": key}
            )
        append_event(
            conn,
            "workspace.notification.recipient.approve",
            {"id": str(key), "channel": channel, "activate": activate_link is not None},
        )
        return _find(conn, key)


def _revoke(conn: Connection, key: UUID, channel: Channel | None) -> None:
    params = {"id": key, "channel": channel}
    conn.execute(
        text("""
        DELETE FROM notification_recipient_link
        WHERE recipient_id=:id AND (CAST(:channel AS text) IS NULL OR channel=:channel)
    """),
        params,
    )
    conn.execute(
        text("""
        DELETE FROM notification_invitation
        WHERE recipient_id=:id AND (CAST(:channel AS text) IS NULL OR channel=:channel)
    """),
        params,
    )
    conn.execute(
        text("""
        UPDATE notification_recipient_event SET state='expired'
        WHERE recipient_id=:id AND state='queued'
            AND (CAST(:channel AS text) IS NULL OR channel=:channel)
    """),
        params,
    )
    append_event(
        conn, "workspace.notification.recipient.revoke", {"id": str(key), "channel": channel}
    )


@router.delete("/{key}/{channel}", response_model=Recipient)
def revoke(request: Request, key: UUID, channel: Channel) -> Recipient:
    with _owner(request).begin() as conn:
        recipient_lock(conn, key)
        _find(conn, key)
        _revoke(conn, key, channel)
        return _find(conn, key)


@router.delete("/{key}", status_code=204)
def delete_recipient(request: Request, key: UUID) -> None:
    with _owner(request).begin() as conn:
        recipient_lock(conn, key)
        _find(conn, key)
        _revoke(conn, key, None)
        conn.execute(
            text("""
            UPDATE notification_recipient SET deleted_at=clock_timestamp(),enabled=false,
                name='[deleted]',description='',profile='{}'
            WHERE id=:id
        """),
            {"id": key},
        )


def queue_event(
    conn: Connection,
    *,
    recipient: UUID,
    link: UUID,
    channel: Channel,
    event: UUID,
    kind: Incident,
    health: str | None = None,
) -> None:
    conn.execute(
        text("""
            INSERT INTO notification_recipient_event
                (id,recipient_id,link_id,channel,event_key,kind,health,expires_at)
            VALUES (:id,:recipient,:link,:channel,:event,:kind,:health,
                clock_timestamp()+interval '5 minutes')
            ON CONFLICT(recipient_id,channel,event_key) DO NOTHING
        """),
        {
            "id": uuid4(),
            "recipient": recipient,
            "link": link,
            "channel": channel,
            "event": event,
            "kind": kind,
            "health": health,
        },
    )


@router.post("/{key}/{channel}/test", status_code=202)
def queue_test(request: Request, key: UUID, channel: Channel, body: TestRequest) -> None:
    with _owner(request).begin() as conn:
        recipient_lock(conn, key)
        target = _find(conn, key)
        if not target.enabled or target.channels.get(channel) != "approved":
            raise HTTPException(409, "recipient_channel_not_enabled")
        if not request.app.state.settings.notification_activation_enabled:
            raise HTTPException(409, "notification_activation_unavailable")
        link = conn.execute(
            text("""
            SELECT id FROM notification_recipient_link WHERE recipient_id=:id AND channel=:channel
        """),
            {"id": key, "channel": channel},
        ).scalar_one()
        queue_event(
            conn, recipient=key, link=link, channel=channel, event=body.event_key, kind="TEST"
        )
        append_event(
            conn, "workspace.notification.recipient.test", {"id": str(key), "channel": channel}
        )


@router.post("/publish", status_code=202)
def publish(request: Request, body: Publication) -> DeliveryBatch:
    engine = _owner(request)
    if not request.app.state.settings.notification_activation_enabled:
        raise HTTPException(409, "notification_activation_unavailable")
    content = body.content.strip()
    is_test = body.kind in ("TEST", "TEST_REPORT")
    if (
        private_content(content)
        or bool(body.png) != (body.kind == "CHART_IMAGE")
        or (not is_test and not content and not body.png)
        or (is_test and content)
        or re.search(r"[\x00-\x09\x0b-\x1f\x7f]", content)
    ):
        raise HTTPException(422, "invalid_research_publication")
    try:
        image = chart_image(body.png) if body.png else None
    except ValueError:
        raise HTTPException(422, "invalid_chart_image") from None
    targets = sorted(body.recipients) if body.recipients is not None else None
    channels = sorted(body.channels)
    audience = ",".join(map(str, targets)) if targets is not None else "all"
    identity = f"{body.kind}\0{audience}\0{','.join(channels)}\0{content}"
    fingerprint = hashlib.sha256(identity.encode() + b"\0" + (image or b"")).hexdigest()
    # Bale interprets several characters as Markdown even without parse_mode.
    content = content.translate(str.maketrans("[]`", "［］｀"))
    with engine.begin() as conn:
        inserted = conn.scalar(
            text("""
            INSERT INTO notification_recipient_publication(id,fingerprint,content,image)
            VALUES(:id,:fingerprint,:content,:image) ON CONFLICT(id) DO NOTHING RETURNING id
        """),
            {"id": body.event_key, "fingerprint": fingerprint, "content": content, "image": image},
        )
        if inserted is None:
            previous = conn.scalar(
                text("""
                SELECT fingerprint FROM notification_recipient_publication WHERE id=:id
            """),
                {"id": body.event_key},
            )
            if previous != fingerprint:
                raise HTTPException(409, "publication_identity_conflict")
            return _batch(conn, body.event_key)
        rows = conn.execute(
            text("""
            SELECT l.id,l.recipient_id,l.channel FROM notification_recipient_link l
            JOIN notification_recipient r ON r.id=l.recipient_id
            WHERE l.approved AND r.enabled AND r.deleted_at IS NULL
            AND l.channel=ANY(CAST(:channels AS text[]))
            AND (CAST(:targets AS uuid[]) IS NULL OR r.id=ANY(CAST(:targets AS uuid[])))
            AND (:is_test OR (
                r.profile->>'access' IS DISTINCT FROM 'technical_only'
                AND (CAST(:topic AS text) IS NULL OR (
                    jsonb_exists(r.profile->'topics', :topic)
                    AND COALESCE(r.profile->'topic_channels'->>CAST(:topic AS text), 'both')
                        IN ('both', l.channel)
                ))
            ))
        """),
            {
                "topic": PUBLICATION_TOPICS.get(body.kind),
                "targets": targets,
                "channels": channels,
                "is_test": is_test,
            },
        ).all()
        if not rows:
            raise HTTPException(409, "no_eligible_recipients")
        for row in rows:
            queue_event(
                conn,
                recipient=row.recipient_id,
                link=row.id,
                channel=row.channel,
                event=body.event_key,
                kind=body.kind,
            )
        append_event(
            conn,
            "workspace.notification.recipient.publish",
            {"id": str(body.event_key), "kind": body.kind},
        )
        return _batch(conn, body.event_key)


def _batch(conn: Connection, key: UUID) -> DeliveryBatch:
    records = conn.execute(
        text("""
        SELECT e.channel,e.kind AS incident,e.state,e.attempts,e.created_at,
               e.recipient_id,r.name AS recipient_name
        FROM notification_recipient_event e
        JOIN notification_recipient r ON r.id=e.recipient_id
        WHERE e.event_key=:key
        ORDER BY r.name,e.channel
    """),
        {"key": key},
    ).mappings()
    return DeliveryBatch(
        event_key=key, records=[BatchDelivery.model_validate(row) for row in records]
    )


@router.get("/batches/{key}", response_model=DeliveryBatch)
def delivery_batch(request: Request, key: UUID) -> DeliveryBatch:
    with _owner(request).connect() as conn:
        batch = _batch(conn, key)
        if not batch.records:
            raise HTTPException(404, "notification_batch_missing")
        return batch


@router.get("/{key}/history", response_model=DeliveryHistory)
def history(request: Request, key: UUID) -> DeliveryHistory:
    with _owner(request).connect() as conn:
        _find(conn, key)
        return DeliveryHistory(
            records=[
                DeliveryRecord.model_validate(row)
                for row in conn.execute(
                    text("""
                    SELECT channel,kind AS incident,state,attempts,created_at
                    FROM notification_recipient_event WHERE recipient_id=:id
                    ORDER BY created_at DESC,id LIMIT 100
                """),
                    {"id": key},
                ).mappings()
            ]
        )

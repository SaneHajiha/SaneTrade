"""Separate recipients, private bot connections and durable per-person delivery."""

from alembic import op

revision = "0010_notification_recipients"
down_revision = "0009_notification_preferences"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE notification_recipient (
            id uuid PRIMARY KEY,
            name text NOT NULL,
            description text NOT NULL,
            enabled boolean NOT NULL DEFAULT false,
            deleted_at timestamptz,
            profile jsonb NOT NULL
        );
        CREATE TABLE notification_recipient_link (
            id uuid PRIMARY KEY,
            recipient_id uuid NOT NULL REFERENCES notification_recipient(id),
            channel text NOT NULL CHECK (channel IN ('bale','telegram')),
            chat bigint NOT NULL CHECK (chat > 0),
            approved boolean NOT NULL DEFAULT false,
            UNIQUE (recipient_id,channel),
            UNIQUE (channel,chat)
        );
        CREATE TABLE notification_invitation (
            digest text PRIMARY KEY,
            recipient_id uuid NOT NULL REFERENCES notification_recipient(id),
            channel text NOT NULL CHECK (channel IN ('bale','telegram')),
            expires_at timestamptz NOT NULL,
            UNIQUE (recipient_id,channel)
        );
        CREATE TABLE notification_bot_cursor (
            channel text PRIMARY KEY,
            next_offset bigint NOT NULL CHECK (next_offset >= 0),
            last_seen timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        CREATE TABLE notification_recipient_event (
            id uuid PRIMARY KEY,
            recipient_id uuid NOT NULL REFERENCES notification_recipient(id),
            link_id uuid NOT NULL,
            channel text NOT NULL CHECK (channel IN ('bale','telegram')),
            kind text NOT NULL,
            event_key uuid NOT NULL,
            health text,
            state text NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued','sending','sent','failed','expired','unknown')),
            attempts integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            ready_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            expires_at timestamptz NOT NULL,
            UNIQUE (recipient_id,channel,event_key)
        );
        CREATE INDEX notification_recipient_event_due
            ON notification_recipient_event (channel,ready_at) WHERE state='queued';
        CREATE INDEX notification_recipient_event_history
            ON notification_recipient_event (recipient_id,created_at DESC);
        CREATE TABLE notification_recipient_cooldown (
            channel text PRIMARY KEY,
            until timestamptz NOT NULL
        );
        CREATE TABLE notification_recipient_incident (
            channel text NOT NULL,
            kind text NOT NULL,
            event_key uuid NOT NULL,
            PRIMARY KEY(channel,kind)
        );
        CREATE TABLE notification_recipient_publication (
            id uuid PRIMARY KEY,
            fingerprint text NOT NULL,
            content text NOT NULL,
            image bytea,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
    """)


def downgrade():
    op.drop_table("notification_recipient_publication")
    for table in (
        "notification_recipient_incident",
        "notification_recipient_cooldown",
        "notification_recipient_event",
        "notification_bot_cursor",
        "notification_invitation",
        "notification_recipient_link",
        "notification_recipient",
    ):
        op.drop_table(table)

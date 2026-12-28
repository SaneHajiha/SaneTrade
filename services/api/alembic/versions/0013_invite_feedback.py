"""Transient invitation diagnostics, without storing the private command."""

from alembic import op

revision = "0013_invite_feedback"
down_revision = "0012_paper"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE notification_invitation
          ADD COLUMN bot_username text,
          ADD COLUMN polled_at timestamptz,
          ADD COLUMN feedback text CHECK (feedback IN ('owner', 'already_linked'))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE notification_invitation
          DROP COLUMN feedback, DROP COLUMN polled_at, DROP COLUMN bot_username
    """)

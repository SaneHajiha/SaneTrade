"""Persist owner selections for operational notifications."""

from alembic import op

revision = "0009_notification_preferences"
down_revision = "0008_owner_fixtures"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE notification_preferences (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            revision integer NOT NULL CHECK (revision > 0),
            document jsonb NOT NULL
        )
    """)


def downgrade():
    op.execute("DROP TABLE notification_preferences")

"""Persist append-only strategy structure events."""

from alembic import op

revision = "0004_structure_journal"
down_revision = "0003_research_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE structure_journal (
            replay_id uuid NOT NULL,
            sequence bigint NOT NULL CHECK(sequence > 0),
            available_at timestamptz NOT NULL,
            box_version bigint,
            event jsonb NOT NULL,
            event_sha256 text NOT NULL CHECK(event_sha256 ~ '^[0-9a-f]{64}$'),
            PRIMARY KEY (replay_id, sequence)
        )
    """)
    op.execute("""
        CREATE INDEX ix_structure_journal_history ON structure_journal
            (replay_id, box_version, available_at, sequence)
    """)
    op.execute("""
        CREATE FUNCTION sanetrade_reject_structure_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER protect_structure_journal
        BEFORE UPDATE OR DELETE OR TRUNCATE ON structure_journal
        FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
    """)


def downgrade():
    op.execute("DROP TABLE structure_journal")
    op.execute("DROP FUNCTION sanetrade_reject_structure_mutation()")

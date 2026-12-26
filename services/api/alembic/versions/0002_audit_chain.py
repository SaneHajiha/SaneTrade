"""Persist ordering for append-only audit events."""

from alembic import op

revision = "0002_audit_chain"
down_revision = "0001_platform"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE audit_events ADD COLUMN chain_index bigint UNIQUE")
    op.execute("""
        CREATE FUNCTION sanetrade_reject_audit_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only' USING ERRCODE = '55000';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER protect_audit_events
        BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_audit_mutation()
    """)


def downgrade():
    op.execute("DROP TRIGGER protect_audit_events ON audit_events")
    op.execute("DROP FUNCTION sanetrade_reject_audit_mutation()")
    op.execute("ALTER TABLE audit_events DROP COLUMN chain_index")

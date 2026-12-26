"""Private, append-only snapshots for the synthetic forward simulator."""

from alembic import op

revision = "0012_paper"
down_revision = "0011_member_workspace"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE workspace_paper (
            signal_id uuid NOT NULL REFERENCES workspace_signals(id),
            position integer NOT NULL CHECK (position BETWEEN 1 AND 512),
            request_id uuid NOT NULL,
            observed_at timestamptz NOT NULL,
            observation jsonb NOT NULL,
            document jsonb NOT NULL,
            PRIMARY KEY(signal_id,position),
            UNIQUE(signal_id,request_id)
        );
        CREATE TRIGGER protect_workspace_paper
        BEFORE UPDATE OR DELETE OR TRUNCATE ON workspace_paper
        FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
    """)


def downgrade():
    op.execute("""
        LOCK TABLE workspace_paper IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM workspace_paper) THEN
                RAISE EXCEPTION 'Paper ledger exists. Preserve it before downgrade.';
            END IF;
        END $$;
        DROP TABLE workspace_paper
    """)

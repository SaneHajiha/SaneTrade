"""Append-only owner reviewed chart annotations."""

from alembic import op

revision = "0008_owner_fixtures"
down_revision = "0007_research_workspace"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE owner_fixtures (
            id uuid PRIMARY KEY,
            parent_id uuid UNIQUE REFERENCES owner_fixtures(id),
            version integer NOT NULL CHECK (version >= 1),
            document jsonb NOT NULL,
            signature text NOT NULL CHECK (signature ~ '^[0-9a-f]{64}$'),
            approved_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TRIGGER protect_owner_fixtures
        BEFORE UPDATE OR DELETE OR TRUNCATE ON owner_fixtures
        FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
    """)


def downgrade():
    op.execute("DROP TABLE owner_fixtures")

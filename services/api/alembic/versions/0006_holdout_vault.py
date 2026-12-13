"""Metadata and one-use claims for locked out-of-sample data."""

from alembic import op

revision = "0006_holdout_vault"
down_revision = "0005_trial_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE research_holdouts (
            id uuid PRIMARY KEY,
            hypothesis uuid NOT NULL REFERENCES research_hypotheses(id),
            object_ref uuid NOT NULL,
            digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
            sealed_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(hypothesis)
        )
    """)
    op.execute("""
        CREATE TABLE research_holdout_claims (
            holdout uuid PRIMARY KEY REFERENCES research_holdouts(id),
            researcher uuid NOT NULL REFERENCES users(id),
            claimed_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    for table in ("research_holdouts", "research_holdout_claims"):
        op.execute(f"""
            CREATE TRIGGER protect_{table}
            BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
        """)


def downgrade():
    op.execute("DROP TABLE research_holdout_claims")
    op.execute("DROP TABLE research_holdouts")

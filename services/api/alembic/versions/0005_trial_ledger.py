"""Lock preregistered hypotheses and record every distinct research trial."""

from alembic import op

revision = "0005_trial_ledger"
down_revision = "0004_structure_journal"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE research_hypotheses (
            id uuid PRIMARY KEY,
            researcher uuid NOT NULL REFERENCES users(id),
            body jsonb NOT NULL,
            digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
            registered_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE research_trials (
            id uuid PRIMARY KEY,
            hypothesis uuid NOT NULL REFERENCES research_hypotheses(id),
            researcher uuid NOT NULL REFERENCES users(id),
            identity text NOT NULL CHECK(identity ~ '^[0-9a-f]{64}$'),
            mode text NOT NULL CHECK(mode IN ('optimizer','manual')),
            details jsonb NOT NULL,
            registered_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(hypothesis, identity)
        )
    """)
    for table in ("research_hypotheses", "research_trials"):
        op.execute(f"""
            CREATE TRIGGER protect_{table}
            BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
        """)


def downgrade():
    op.execute("DROP TABLE research_trials")
    op.execute("DROP TABLE research_hypotheses")

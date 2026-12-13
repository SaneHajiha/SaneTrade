"""Persist immutable synthetic strategy drafts and their queued runs."""

from alembic import op

revision = "0007_research_workspace"
down_revision = "0006_holdout_vault"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE workspace_strategies (
            id uuid PRIMARY KEY,
            parent_id uuid REFERENCES workspace_strategies(id),
            spec jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE workspace_runs (
            id uuid PRIMARY KEY REFERENCES research_jobs(id),
            strategy_id uuid NOT NULL REFERENCES workspace_strategies(id),
            mode text NOT NULL CHECK (mode IN ('replay','grid')),
            candidates int NOT NULL CHECK(candidates BETWEEN 1 AND 1000)
        )
    """)
    op.execute("""
        CREATE TABLE workspace_ai_runs (
            id uuid PRIMARY KEY,
            panel text NOT NULL CHECK (panel IN ('live','research')),
            model_digest text NOT NULL CHECK (model_digest ~ '^[0-9a-f]{64}$'),
            report jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE workspace_signals (
            id uuid PRIMARY KEY,
            supersedes uuid UNIQUE REFERENCES workspace_signals(id),
            document jsonb NOT NULL,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    for table in (
        "workspace_strategies",
        "workspace_runs",
        "workspace_ai_runs",
        "workspace_signals",
    ):
        op.execute(f"""
            CREATE TRIGGER protect_{table}
            BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
        """)


def downgrade():
    op.execute("DROP TABLE workspace_signals")
    op.execute("DROP TABLE workspace_ai_runs")
    op.execute("DROP TABLE workspace_runs")
    op.execute("DROP TABLE workspace_strategies")

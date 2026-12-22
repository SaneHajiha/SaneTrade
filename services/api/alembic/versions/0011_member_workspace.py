"""Separate delegated research records from the legacy owner workspace."""

from alembic import op

revision = "0011_member_workspace"
down_revision = "0010_notification_recipients"
branch_labels = None
depends_on = None

TABLES = (
    "workspace_member_strategies",
    "workspace_member_runs",
    "workspace_member_ai_runs",
)


def upgrade():
    op.execute("""
        CREATE TABLE workspace_member_strategies (
            owner_login text NOT NULL,
            id uuid PRIMARY KEY,
            parent_id uuid,
            spec jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (owner_login,id),
            FOREIGN KEY (owner_login,parent_id)
                REFERENCES workspace_member_strategies(owner_login,id)
        );
        CREATE TABLE workspace_member_runs (
            owner_login text NOT NULL,
            id uuid PRIMARY KEY REFERENCES research_jobs(id),
            strategy_id uuid NOT NULL,
            mode text NOT NULL CHECK (mode IN ('replay','grid')),
            candidates int NOT NULL CHECK (candidates BETWEEN 1 AND 1000),
            FOREIGN KEY (owner_login,strategy_id)
                REFERENCES workspace_member_strategies(owner_login,id)
        );
        CREATE TABLE workspace_member_ai_runs (
            owner_login text NOT NULL,
            id uuid PRIMARY KEY,
            panel text NOT NULL CHECK (panel = 'research'),
            model_digest text NOT NULL CHECK (model_digest ~ '^[0-9a-f]{64}$'),
            report jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX member_strategy_listing ON workspace_member_strategies
            (owner_login,created_at DESC,id);
        CREATE INDEX member_run_listing ON workspace_member_runs (owner_login,mode,id);
        CREATE INDEX member_ai_listing ON workspace_member_ai_runs
            (owner_login,created_at DESC,id);
    """)
    for table in TABLES:
        op.execute(f"""
            CREATE TRIGGER protect_{table}
            BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION sanetrade_reject_structure_mutation()
        """)
    op.execute("""
        CREATE VIEW workspace_scoped_strategies AS
            SELECT NULL::text owner_login,id,parent_id,spec,created_at FROM workspace_strategies
            UNION ALL SELECT owner_login,id,parent_id,spec,created_at
            FROM workspace_member_strategies;
        CREATE VIEW workspace_scoped_runs AS
            SELECT NULL::text owner_login,id,strategy_id,mode,candidates FROM workspace_runs
            UNION ALL SELECT owner_login,id,strategy_id,mode,candidates FROM workspace_member_runs;
        CREATE VIEW workspace_scoped_ai_runs AS
            SELECT NULL::text owner_login,id,panel,model_digest,report,created_at
            FROM workspace_ai_runs
            UNION ALL SELECT owner_login,id,panel,model_digest,report,created_at
            FROM workspace_member_ai_runs;
    """)


def downgrade():
    # Wait for outstanding writes before checking emptiness. Keep the locks
    # until DROP or rollback, and require a fresh snapshot after the wait.
    op.execute("""
        LOCK TABLE workspace_member_strategies, workspace_member_runs,
                   workspace_member_ai_runs IN ACCESS EXCLUSIVE MODE;
    """)
    op.execute("""
        DO $$ BEGIN
            IF current_setting('transaction_isolation') NOT IN
                ('read committed', 'read uncommitted') THEN
                RAISE EXCEPTION 'Member rollback requires a fresh read committed snapshot.';
            END IF;
            IF EXISTS (SELECT 1 FROM workspace_member_strategies)
               OR EXISTS (SELECT 1 FROM workspace_member_runs)
               OR EXISTS (SELECT 1 FROM workspace_member_ai_runs) THEN
                RAISE EXCEPTION 'Member research exists. Keep schema or migrate data privately.';
            END IF;
        END $$;
    """)
    op.execute(
        "DROP VIEW workspace_scoped_ai_runs, workspace_scoped_runs, workspace_scoped_strategies"
    )
    op.drop_table("workspace_member_ai_runs")
    op.drop_table("workspace_member_runs")
    op.drop_table("workspace_member_strategies")

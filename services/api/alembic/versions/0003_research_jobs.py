"""Persist research jobs, worker leases, and resumable checkpoints."""

from alembic import op

revision = "0003_research_jobs"
down_revision = "0002_audit_chain"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE research_jobs (
            id uuid PRIMARY KEY,
            input_sha256 text NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
            seed bigint NOT NULL CHECK (seed >= 0),
            status text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','cancelled','failed','done')),
            created_at timestamptz NOT NULL DEFAULT now(),
            position bigint NOT NULL DEFAULT 0 CHECK (position >= 0),
            checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
            result jsonb,
            lease uuid,
            lease_until timestamptz,
            CHECK ((status = 'running') = (lease IS NOT NULL)),
            CHECK ((lease IS NULL) = (lease_until IS NULL)),
            CHECK ((status IN ('failed','done')) = (result IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE INDEX ix_research_jobs_available ON research_jobs (created_at, id)
        WHERE status IN ('queued','running')
    """)


def downgrade():
    op.execute("DROP TABLE research_jobs")

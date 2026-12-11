"""Create the platform tables."""

from alembic import op

revision = "0001_platform"
down_revision = None
branch_labels = None
depends_on = None

TABLES = {
    "users": """
        id uuid PRIMARY KEY,
        login text NOT NULL UNIQUE,
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now()
    """,
    "roles": """name text PRIMARY KEY
        CHECK (name IN ('owner','operator','researcher','viewer'))""",
    "user_roles": """
        user_id uuid REFERENCES users(id), role text REFERENCES roles(name),
        PRIMARY KEY (user_id, role)
    """,
    "audit_events": """
        id uuid PRIMARY KEY, actor_id uuid REFERENCES users(id), action text NOT NULL,
        occurred_at timestamptz NOT NULL DEFAULT now(), payload jsonb NOT NULL,
        previous_hash text, event_hash text NOT NULL UNIQUE
    """,
    "outbox": """
        id uuid PRIMARY KEY, topic text NOT NULL, payload jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        available_at timestamptz NOT NULL DEFAULT now(),
        attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
        max_attempts integer NOT NULL CHECK (max_attempts > 0),
        lease_token uuid, delivered_at timestamptz, dead_at timestamptz,
        CHECK (delivered_at IS NULL OR dead_at IS NULL)
    """,
    "outbox_receipts": """
        message_id uuid PRIMARY KEY REFERENCES outbox(id),
        processed_at timestamptz NOT NULL DEFAULT now()
    """,
    "decisions": """
        id text PRIMARY KEY, value jsonb, status text NOT NULL,
        rationale text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
        CHECK (status <> 'OPEN' OR value IS NULL)
    """,
    "parameter_definitions": """
        key text NOT NULL, schema_version integer NOT NULL CHECK (schema_version > 0),
        unit text NOT NULL CHECK (btrim(unit) <> ''), definition jsonb NOT NULL,
        PRIMARY KEY (key, schema_version)
    """,
    "symbol_specs": """
        id uuid PRIMARY KEY, symbol text NOT NULL, broker_symbol text NOT NULL,
        observed_at timestamptz NOT NULL, tick_size numeric NOT NULL CHECK (tick_size > 0),
        contract_size numeric NOT NULL CHECK (contract_size > 0), specs jsonb NOT NULL,
        UNIQUE (symbol, broker_symbol, observed_at)
    """,
    "account_profiles": """
        id uuid PRIMARY KEY, external_ref text NOT NULL,
        observed_at timestamptz NOT NULL, equity numeric NOT NULL,
        currency text NOT NULL, leverage integer NOT NULL CHECK (leverage > 0),
        margin_mode text NOT NULL, UNIQUE (external_ref, observed_at)
    """,
}


def upgrade():
    for name, columns in TABLES.items():
        op.execute(f"CREATE TABLE {name} ({columns})")
    op.execute("INSERT INTO roles VALUES ('owner'), ('operator'), ('researcher'), ('viewer')")
    op.execute("""
        CREATE INDEX ix_outbox_pending ON outbox (available_at, id)
        WHERE delivered_at IS NULL AND dead_at IS NULL
    """)


def downgrade():
    for name in reversed(TABLES):
        op.execute(f"DROP TABLE {name}")

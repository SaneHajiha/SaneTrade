from concurrent.futures import ThreadPoolExecutor
from time import sleep
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api.db import connect
from services.api.main import make_app
from services.api.outbox import claim, deliver, enqueue, run_next
from services.api.settings import Settings

pytestmark = pytest.mark.postgres


@pytest.fixture
def database(monkeypatch):
    import os

    url = os.environ.get("SANETRADE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL DSN not provided")
    settings = Settings(database_url=url)
    engine = connect(settings)
    with engine.begin() as conn:
        namespace = f"test_{uuid4().hex}"
        conn.execute(text(f'CREATE SCHEMA "{namespace}"'))
    config = Config("alembic.ini")

    def migrate(target):
        with engine.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{namespace}"'))
            config.attributes["connection"] = conn
            command.upgrade(config, "head") if target == "head" else command.downgrade(
                config, "base"
            )

    from sqlalchemy import event

    def choose_schema(connection, record):
        with connection.cursor() as cursor:
            cursor.execute(f'SET search_path TO "{namespace}"')
        connection.commit()

    event.listen(engine, "connect", choose_schema)
    engine.dispose()
    try:
        migrate("head")
        yield settings, engine, migrate
    finally:
        event.remove(engine, "connect", choose_schema)
        engine.dispose()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{namespace}" CASCADE'))
        engine.dispose()


def test_migration_both_directions_and_readiness(database):
    settings, engine, migrate = database
    with TestClient(make_app(settings)) as client:
        assert client.get("/ready").json() == {"status": "ready", "database": "reachable"}
    migrate("base")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('outbox')")).scalar() is None
    migrate("head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM roles")).scalar_one() == 4


def test_a11_queue_1000_messages_eight_workers(database):
    _, engine, _ = database
    key = uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE side_effect (id uuid PRIMARY KEY)"))
        enqueue(conn, key, "work", {"i": 0})
        enqueue(conn, key, "work", {"i": 0})
        for i in range(1, 1000):
            enqueue(conn, uuid4(), "work", {"i": i})

    # Claim in one process, leave the lease unacknowledged, then start replacement workers.
    interrupted = claim(engine, lease_seconds=1)
    assert interrupted is not None
    sleep(1.05)

    def business_effect(conn, msg):
        conn.execute(text("INSERT INTO side_effect VALUES (:id)"), {"id": msg.id})

    def drain():
        while run_next(engine, business_effect):
            pass

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: drain(), range(8)))
    assert not deliver(engine, interrupted, business_effect)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM side_effect")).scalar_one() == 1000
        assert conn.execute(text("SELECT count(*) FROM outbox_receipts")).scalar_one() == 1000
        assert (
            conn.execute(
                text("SELECT count(*) FROM outbox WHERE delivered_at IS NULL")
            ).scalar_one()
            == 0
        )

    poison = uuid4()
    with engine.begin() as conn:
        enqueue(conn, poison, "poison", {}, 2)

    def fail(conn, msg):
        business_effect(conn, msg)
        raise ValueError("Synthetic failure")

    for _ in range(2):
        with pytest.raises(ValueError, match="Synthetic failure"):
            run_next(engine, fail, retry_seconds=0)
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT dead_at FROM outbox WHERE id=:id"), {"id": poison}
            ).scalar_one()
            is not None
        )
        assert conn.execute(text("SELECT count(*) FROM side_effect")).scalar_one() == 1000

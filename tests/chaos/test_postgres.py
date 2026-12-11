from concurrent.futures import ThreadPoolExecutor
from time import sleep
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from services.api import research_jobs
from services.api.audit import append_event, first_invalid_index
from services.api.db import connect
from services.api.main import make_app
from services.api.outbox import claim, deliver, enqueue, run_next
from services.api.settings import Settings
from services.api.telemetry import queue_metrics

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


def test_synthetic_audit_chain_and_mutation_protection(database):
    _, engine, _ = database

    def append(index):
        with engine.begin() as conn:
            append_event(conn, "SYNTHETIC action", {"index": index, "fraction": -0.0})

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, range(16)))

    for sql in (
        "UPDATE audit_events SET payload = '{}'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
    ):
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
            conn.execute(text(sql))

    with engine.begin() as conn:
        assert first_invalid_index(conn) is None
        assert conn.scalar(text("SELECT count(*) FROM audit_events")) == 16
        conn.execute(text("ALTER TABLE audit_events DISABLE TRIGGER protect_audit_events"))
        conn.execute(text("UPDATE audit_events SET payload = '{}' WHERE chain_index = 7"))
        assert first_invalid_index(conn) == 7


def test_synthetic_research_cancel_checkpoint_and_resume(database):
    _, engine, _ = database
    job = uuid4()
    identity = "a" * 64
    with engine.begin() as conn:
        research_jobs.submit(conn, job, identity, 247)
        research_jobs.submit(conn, job, identity, 247)
        start = research_jobs.claim(conn, 60)
        assert start is not None
        assert research_jobs.checkpoint(conn, start, 2, {"candidate": 7}, lease_seconds=60)
        assert research_jobs.checkpoint(conn, start, 2, {"candidate": 7}, lease_seconds=60)
        assert not research_jobs.checkpoint(conn, start, 2, {"candidate": 8}, lease_seconds=60)
        assert research_jobs.cancel(conn, job)
        assert not research_jobs.finish(conn, start, {"status": "stale"}, "done")
        assert research_jobs.resume(conn, job)
    with engine.begin() as conn:
        resumed = research_jobs.claim(conn, 60)
        assert resumed is not None
        assert resumed.lease_id != start.lease_id
        assert resumed.input_sha256 == identity and resumed.seed == 247
        assert resumed.position == 2 and resumed.checkpoint == {"candidate": 7}
        conn.execute(
            text("""
            UPDATE research_jobs SET lease_until=clock_timestamp() WHERE id=:job
        """),
            {"job": job},
        )
        replacement = research_jobs.claim(conn, 60)
        assert replacement is not None and replacement.checkpoint == resumed.checkpoint
        assert not research_jobs.finish(conn, resumed, {"status": "stale"}, "done")
        assert research_jobs.finish(conn, replacement, {"candidate": 7}, "done")
        assert not research_jobs.resume(conn, job)
        assert research_jobs.claim(conn, 60) is None
        assert conn.scalar(text("SELECT result FROM research_jobs WHERE id=:id"), {"id": job}) == {
            "candidate": 7,
        }


def test_synthetic_due_queue_lag_gauges(database):
    _, engine, _ = database
    with engine.begin() as conn:
        assert "\nsanetrade_queue_due 0\n" in queue_metrics(conn)
        key = uuid4()
        enqueue(conn, key, "SYNTHETIC", {})
        conn.execute(
            text("UPDATE outbox SET created_at=now() - interval '30 seconds' WHERE id=:id"),
            {"id": key},
        )
        assert "\nsanetrade_queue_due 1\n" in queue_metrics(conn)
        value = queue_metrics(conn).splitlines()[-1].split()[-1]
        assert float(value) >= 30

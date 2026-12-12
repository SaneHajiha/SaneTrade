import json
import secrets
from base64 import b32encode
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import sleep, time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from packages.strategy_core.structure import BoxVersion, StructureEvent
from services.api import research_jobs
from services.api.audit import append_event, first_invalid_index
from services.api.auth import password_verifier, totp_value
from services.api.db import connect
from services.api.holdout import claim as claim_holdout
from services.api.holdout import seal as seal_holdout
from services.api.main import make_app
from services.api.outbox import claim, deliver, enqueue, run_next
from services.api.owner_fixtures import OwnerFixture, ReviewedFixture, fixture_signature
from services.api.research_worker import step as work_step
from services.api.settings import Settings
from services.api.structure_journal import append_structure, box_as_of
from services.api.telemetry import queue_metrics
from services.api.trial_ledger import Hypothesis, Trial, preregister, record_trial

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


def test_workspace_versions_resume_checkpoint_and_access(database, tmp_path, monkeypatch):
    settings, engine, _ = database
    unknown = secrets.token_urlsafe(24)
    identities = []
    credentials = {}
    salt = secrets.token_bytes(16)
    verifier = password_verifier(unknown, salt)
    for role in ("owner", "viewer"):
        seed = secrets.token_bytes(20)
        credentials[role] = seed
        identities.append(
            dict(
                login=role,
                role=role,
                salt=salt.hex(),
                verifier=verifier,
                totp=b32encode(seed).decode(),
            )
        )
    path = tmp_path / "workspace-auth.json"
    signing_key = secrets.token_bytes(32)
    path.write_text(
        json.dumps({"identities": identities, "fixture_key": signing_key.hex()}), encoding="utf-8"
    )
    path.chmod(0o600)
    settings = settings.model_copy(
        update={"auth_file": path, "auth_counter_file": tmp_path / "otp"}
    )
    monkeypatch.setattr("services.api.main.connect", lambda settings: engine)
    with TestClient(make_app(settings)) as client:

        def auth(role):
            payload = dict(
                login=role, password=unknown, code=totp_value(credentials[role], int(time()) // 30)
            )
            return {
                "Authorization": "Bearer "
                + client.post("/v1/auth/login", json=payload).json()["access_token"]
            }

        assert client.get("/v1/workspace/runs").status_code == 403
        owner, viewer = auth("owner"), auth("viewer")
        base = dict(title="نسخه آزمایشی", spread_ticks=2, fee_minor=1, atr_ticks=4)
        address = "/v1/workspace/strategies"
        assert client.post(address, json=base, headers=viewer).status_code == 403
        rejected = client.post(address, json={**base, "surprise": unknown}, headers=owner)
        assert rejected.status_code == 422 and unknown not in rejected.text
        first = client.post(address, json=base, headers=owner).json()
        second = client.post(
            address, json={**base, "fee_minor": 3, "parent_id": first["id"]}, headers=owner
        ).json()
        assert second["id"] != first["id"] and second["parent_id"] == first["id"]
        assert len(client.get(address, headers=viewer).json()) == 2
        route = "/v1/workspace/runs"
        body = dict(id=str(uuid4()), strategy_id=second["id"], mode="grid", seed=247, candidates=26)
        assert client.post(route, json=body, headers=owner).status_code == 201
        assert client.post(route, json={**body, "seed": 3}, headers=owner).status_code == 409
        run = route + "/" + body["id"]
        assert client.post(run + "/process", headers=owner).json()["position"] == 25
        repeated = client.post(route, json=body, headers=owner)
        assert repeated.json()["position"] == 25
        assert client.post(run + "/cancel", headers=owner).json()["status"] == "cancelled"
        assert client.post(run + "/process", headers=owner).status_code == 409
        assert client.post(run + "/resume", headers=owner).json()["position"] == 25
        finished = client.post(run + "/process", headers=owner).json()
        assert (finished["status"], finished["position"], finished["provenance"]) == (
            "done",
            26,
            "SYNTHETIC",
        )
        assert client.get("/v1/workspace/audit", headers=viewer).status_code == 403
        assert len(client.get("/v1/workspace/audit", headers=owner).json()) == 7
        with engine.connect() as conn:
            assert first_invalid_index(conn) is None

        queued = {**body, "id": str(uuid4()), "candidates": 51}
        assert client.post(route, json=queued, headers=owner).status_code == 201
        assert [work_step(engine) for _ in range(4)] == [True, True, True, False]
        completed = client.get(route, headers=owner).json()
        assert next(row for row in completed if row["id"] == queued["id"])["position"] == 51

        assert (
            client.post("/v1/workspace/ai/runs", json={"panel": "live"}, headers=viewer).status_code
            == 403
        )
        live = client.post("/v1/workspace/ai/runs", json={"panel": "live"}, headers=owner).json()
        lab = client.post("/v1/workspace/ai/runs", json={"panel": "research"}, headers=owner).json()
        assert live["rounds"] == 2 and live["agreement"] == "disagreement"
        assert len({record["role"] for item in (live, lab) for record in item["records"]}) == 16
        assert len(client.get("/v1/workspace/ai/runs", headers=viewer).json()) == 2

        now = datetime.now(UTC)
        contract = dict(
            side="LONG",
            entry_ticks=100,
            stop_ticks=80,
            target_ticks=140,
            available_at=(now - timedelta(seconds=2)).isoformat(),
            expires_at=(now + timedelta(minutes=10)).isoformat(),
        )
        endpoint = "/v1/workspace/signals"
        assert (
            client.post(endpoint, json={**contract, "stop_ticks": 110}, headers=owner).status_code
            == 422
        )
        original = client.post(endpoint, json=contract, headers=owner).json()
        superseded = {**contract, "entry_ticks": 105, "supersedes": original["id"]}
        assert client.post(endpoint, json=superseded, headers=owner).status_code == 201
        assert client.post(endpoint, json=superseded, headers=owner).status_code == 409
        listing = client.get(endpoint, headers=viewer).json()
        assert [row["status"] for row in listing] == ["ACTIVE", "SUPERSEDED"]

        fixture_path = "/v1/workspace/owner-fixtures"
        fixture = {
            "source": "OWNER_REFERENCE",
            "time_basis": "UNVERIFIED_DST",
            "source_sha256": "f" * 64,
            "input_offset_seconds": 7200,
            "timeframe": "H4",
            "direction": "DOWN",
            "rationale": "یادداشت ساختگی برای آزمون.",
            "from_time": 1773648000,
            "through_time": 1773662400,
            "marks": [
                {"label": role, "display_time": 1773648000, "price": str(price)}
                for role, price in (("A", 3405), ("B", 3392), ("BOX_LOW", 3390), ("BOX_HIGH", 3410))
            ],
        }
        assert client.post(fixture_path, json=fixture, headers=viewer).status_code == 403
        assert client.get(fixture_path, headers=viewer).status_code == 403
        assert (
            client.post(
                fixture_path, json={**fixture, "source": "SYNTHETIC"}, headers=owner
            ).status_code
            == 422
        )
        first = client.post(fixture_path, json=fixture, headers=owner).json()
        assert first["version"] == 1 and first["comparison_status"] == "BLOCKED_BASELINE_OPEN"
        signed = ReviewedFixture.model_validate(first)
        assert signed.signature == fixture_signature(
            signing_key, signed.id, 1, signed.approved_at, OwnerFixture.model_validate(fixture)
        )
        next_revision = {**fixture, "parent_id": first["id"]}
        assert client.post(fixture_path, json=next_revision, headers=owner).json()["version"] == 2
        assert client.post(fixture_path, json=next_revision, headers=owner).status_code == 409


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


def test_synthetic_box_history_is_append_only_and_as_of(database):
    _, engine, _ = database
    replay_id = uuid4()
    now = datetime(2026, 3, 16, tzinfo=UTC)
    later = now + timedelta(hours=4)
    temp = BoxVersion(1, "DOWN", 50, 80, Decimal(65), None, now, 1)
    invalid = BoxVersion(1, "DOWN", 50, 80, Decimal(65), None, now, 1, "INVALIDATED")
    events = (
        StructureEvent(1, "a" * 64, now, "BOX_CREATED", 3, "DOWN", temp),
        StructureEvent(2, "b" * 64, later, "BOX_INVALIDATED", 5, "DOWN", invalid),
    )
    with engine.begin() as conn:
        append_structure(conn, replay_id, events)
        append_structure(conn, replay_id, events)
        assert box_as_of(conn, replay_id, 1, now)["status"] == "TEMP"
        assert box_as_of(conn, replay_id, 1, later)["status"] == "INVALIDATED"
    with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
        conn.execute(text("DELETE FROM structure_journal"))


def test_synthetic_preregistration_and_trial_dedup_include_manual_runs(database):
    _, engine, _ = database
    key, actor = uuid4(), uuid4()
    definition = Hypothesis(
        provenance="SYNTHETIC",
        statement="A synthetic research hypothesis",
        objective="expectancy",
        dataset_sha256="a" * 64,
        evaluation_policy_sha256="b" * 64,
    )
    trial = Trial(
        fold="wf-1", stage="validation", seed=247, code_sha256="c" * 64, parameter_sha256="d" * 64
    )
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users(id, login) VALUES(:id, 'synthetic')"), {"id": actor})
        with pytest.raises(ValueError, match="preregistered"):
            record_trial(conn, uuid4(), actor, key, "manual", trial)
        digest = preregister(conn, key, actor, definition)
        assert preregister(conn, key, actor, definition) == digest
        first = record_trial(conn, uuid4(), actor, key, "manual", trial)
        assert record_trial(conn, uuid4(), actor, key, "optimizer", trial) == first
        assert conn.scalar(text("SELECT count(*) FROM research_trials WHERE mode='manual'")) == 1
        with pytest.raises(ValueError, match="immutable"):
            preregister(conn, key, actor, definition.model_copy(update={"objective": "different"}))


def test_synthetic_holdout_owner_only_one_use_and_audit(database):
    _, engine, _ = database
    owner, observer, hypothesis, vault, object_ref = (uuid4() for _ in range(5))
    with engine.begin() as conn:
        for actor, login in ((owner, "synthetic-owner"), (observer, "synthetic-observer")):
            conn.execute(
                text("INSERT INTO users(id, login) VALUES(:id, :login)"),
                {"id": actor, "login": login},
            )
        conn.execute(text("INSERT INTO user_roles VALUES(:id, 'owner')"), {"id": owner})
        preregister(
            conn,
            hypothesis,
            owner,
            Hypothesis(
                provenance="SYNTHETIC",
                statement="A synthetic holdout test",
                objective="expectancy",
                dataset_sha256="a" * 64,
                evaluation_policy_sha256="b" * 64,
            ),
        )
        seal_holdout(
            conn,
            actor=owner,
            holdout=vault,
            hypothesis=hypothesis,
            object_ref=object_ref,
            expected_sha256="c" * 64,
        )
        with pytest.raises(PermissionError, match="owner"):
            claim_holdout(conn, actor=observer, holdout=vault)
    with engine.begin() as conn:
        assert claim_holdout(conn, actor=owner, holdout=vault).object_ref == object_ref
    with engine.begin() as conn:
        with pytest.raises(PermissionError, match="previously"):
            claim_holdout(conn, actor=owner, holdout=vault)
        events = conn.execute(
            text("SELECT action FROM audit_events ORDER BY chain_index")
        ).scalars()
        assert list(events) == ["holdout.sealed", "holdout.claimed"]
        assert first_invalid_index(conn) is None

import json
import secrets
import struct
import zlib
from base64 import b32encode, b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from time import sleep, time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from packages.strategy_core.structure import BoxVersion, StructureEvent
from services.api import research_jobs
from services.api.audit import append_event, first_invalid_index
from services.api.auth import password_verifier, totp_value
from services.api.bot_delivery import Bot, ProviderRejected
from services.api.db import connect
from services.api.holdout import claim as claim_holdout
from services.api.holdout import seal as seal_holdout
from services.api.main import make_app
from services.api.outbox import claim, deliver, enqueue, run_next
from services.api.owner_fixtures import OwnerFixture, ReviewedFixture, fixture_signature
from services.api.recipient_dispatch import poll, send_one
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


def test_recipient_owner_approval_publication_dedup_and_isolation(database, monkeypatch):
    settings, engine, _ = database
    settings = settings.model_copy(update={"notification_activation_enabled": True})
    monkeypatch.setattr("services.api.main.connect", lambda settings: engine)
    owner_session, viewer_session = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    owner = {"Authorization": "Bearer " + owner_session}
    viewer = {"Authorization": "Bearer " + viewer_session}
    base = "/v1/workspace/notifications/recipients"
    deliveries, updates = [], []

    def transport(host, path, body):
        if path.endswith("/getMe"):
            return {"ok": True, "result": {"is_bot": True, "username": "ExampleBot"}}
        if path.endswith("/getUpdates"):
            return {"ok": True, "result": updates}
        deliveries.append(body)
        if body["chat_id"] == 201:
            raise ProviderRejected(403)
        return {"ok": True, "result": {"message_id": 88}}

    fake = Bot("telegram", SecretStr("123456:synthetic_fixture"), 900, transport)
    app = make_app(settings)
    with TestClient(app) as client:
        app.state.auth = SimpleNamespace(
            session={
                owner_session: (0.0, "owner", "fixture-owner"),
                viewer_session: (0.0, "viewer", "fixture-viewer"),
            }.get
        )
        assert client.get(base).status_code == 403
        library = "/v1/workspace/baseline-library"
        assert client.get(library, headers=viewer).status_code == 403
        assert client.get(library, headers=owner).json()["decision"] == "NO_CANDIDATE"
        assert client.post(base, json={"name": "Viewer"}, headers=viewer).status_code == 403
        ids = []
        body = {"name": "نمونه دعوت", "topics": ["ai_analysis", "chart_image"], "enabled": True}
        for i, chat in enumerate((201, 202), 1):
            entry = client.post(base, json=body, headers=owner).json()
            key = entry["id"]
            ids.append(key)
            assert entry["enabled"] is False
            invite = base + f"/{key}/telegram/invite"
            command = client.post(invite, headers=owner).json()["command"]
            updates[:] = [
                {
                    "update_id": i * 10 + offset,
                    "message": {
                        "text": command,
                        "chat": {"type": mode, "id": target},
                        "from": {"id": target, "is_bot": False},
                    },
                }
                for offset, (mode, target) in enumerate(
                    (("group", chat), ("private", 900), ("private", chat))
                )
            ]
            claim = updates.pop()
            if i == 2:
                updates[-1]["message"]["chat"]["id"] = 201
                updates[-1]["message"]["from"]["id"] = 201
            poll(engine, fake)
            waiting = next(
                row for row in client.get(base, headers=owner).json() if row["id"] == key
            )
            meta = waiting["invitations"]["telegram"]
            assert meta["feedback"] == ("owner" if i == 1 else "already_linked")
            assert meta["bot_username"] == "ExampleBot" and meta["polled_at"]
            assert waiting["channels"] == {"telegram": "invited"}
            assert command.split()[1] not in repr(waiting) and not deliveries
            updates.append(claim)
            poll(engine, fake)
            poll(engine, fake)
            entry = next(
                item for item in client.get(base, headers=owner).json() if item["id"] == key
            )
            assert entry["channels"] == {"telegram": "pending"}
            assert "chat" not in repr(entry) and command not in repr(entry)
            test_addr = base + f"/{key}/telegram/test"
            test_body = {"event_key": str(uuid4()), "confirmed": True}
            assert client.post(test_addr, json=test_body, headers=owner).status_code == 409
            approval = base + f"/{key}/telegram/approve"
            assert not entry["invitations"]
            assert (
                client.post(approval + f"?activate_link={uuid4()}", headers=owner).status_code
                == 409
            )
            link = entry["pending_links"]["telegram"]
            url = approval + ("?activate_link=" + link if i == 1 else "")
            approved = client.post(url, headers=owner)
            assert approved.status_code == 200 and approved.json()["enabled"] == (i == 1)
            assert client.post(url, headers=owner).status_code == 409
            assert client.put(base + "/" + key, json=body, headers=owner).status_code == 200
            assert client.post(test_addr, json=test_body, headers=owner).status_code == 202
            assert client.post(test_addr, json=test_body, headers=owner).status_code == 202
        quiet = {**body, "quiet_hours": {"starts": "23:00", "ends": "07:00"}}
        assert client.put(base + "/" + ids[0], json=quiet, headers=owner).status_code == 200
        during_quiet = datetime(2026, 12, 12, 20, tzinfo=UTC)
        assert send_one(engine, fake, now=during_quiet)
        assert [row["chat_id"] for row in deliveries] == [202]
        assert not send_one(engine, fake, now=during_quiet)
        assert send_one(engine, fake, now=during_quiet + timedelta(hours=8))
        assert not send_one(engine, fake, now=during_quiet + timedelta(hours=8))
        assert [row["chat_id"] for row in deliveries] == [202, 201]
        assert client.put(base + "/" + ids[0], json=body, headers=owner).status_code == 200
        publication = dict(
            event_key=str(uuid4()), confirmed=True, kind="AI_ANALYSIS", content="نمونه پژوهشی"
        )
        restricted = {**body, "topic_channels": {"ai_analysis": "bale"}}
        assert client.put(base + "/" + ids[0], json=restricted, headers=owner).status_code == 200
        blocked = {**publication, "event_key": str(uuid4()), "recipients": [ids[0]]}
        assert client.post(base + "/publish", json=blocked, headers=owner).status_code == 409
        assert client.put(base + "/" + ids[0], json=body, headers=owner).status_code == 200
        for _ in range(2):
            assert (
                client.post(base + "/publish", json=publication, headers=owner).status_code == 202
            )
        assert (
            client.post(
                base + "/publish", json={**publication, "content": "تغییر"}, headers=owner
            ).status_code
            == 409
        )
        assert client.delete(base + f"/{ids[0]}/telegram", headers=owner).status_code == 200
        assert send_one(engine, fake) and not send_one(engine, fake)
        assert [row["chat_id"] for row in deliveries] == [202, 201, 202]
        history = client.get(base + f"/{ids[1]}/history", headers=owner).json()
        assert [item["state"] for item in history["records"]] == ["sent", "sent"]
        assert history["records"][0]["incident"] == "AI_ANALYSIS"

        def chunk(name, data):
            return (
                struct.pack(">I", len(data))
                + name
                + data
                + struct.pack(">I", zlib.crc32(name + data))
            )

        png = (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0"))
            + chunk(b"IEND", b"")
        )
        photo = {
            **publication,
            "event_key": str(uuid4()),
            "kind": "CHART_IMAGE",
            "png": b64encode(png).decode(),
        }
        assert client.post(base + "/publish", json=photo, headers=owner).status_code == 202
        assert send_one(engine, fake) and not send_one(engine, fake)
        assert deliveries[-1]["photo"] == png
        assert deliveries[-1]["chat_id"] == 202
        automatic_key = uuid4()
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO notification_recipient_event
                    (id,recipient_id,link_id,channel,kind,event_key,expires_at)
                SELECT :id,recipient_id,id,channel,'DAILY_HEALTH',:id,
                       clock_timestamp()+interval '10 minutes'
                FROM notification_recipient_link WHERE recipient_id=:recipient
            """),
                {"id": automatic_key, "recipient": ids[1]},
            )
        selected = {
            "event_key": str(uuid4()),
            "confirmed": True,
            "kind": "MANUAL_TEXT",
            "content": "متن آزمایش انتخاب مقصد",
            "recipients": [ids[1]],
            "channels": ["telegram"],
        }
        for _ in range(2):
            staged = client.post(base + "/publish", json=selected, headers=owner)
            assert staged.status_code == 202
            assert staged.json()["records"][0]["recipient_id"] == ids[1]
        assert send_one(engine, fake, automatic=False) and not send_one(
            engine, fake, automatic=False
        )
        with engine.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT state FROM notification_recipient_event WHERE id=:id"),
                    {"id": automatic_key},
                )
                == "queued"
            )
        assert deliveries[-1]["chat_id"] == 202 and selected["content"] in deliveries[-1]["text"]
        report = client.get(base + "/batches/" + selected["event_key"], headers=owner)
        assert len(report.json()["records"]) == 1
        assert report.json()["records"][0]["state"] == "sent"
        assert client.delete(base + "/" + ids[1], headers=owner).status_code == 204
        assert len(client.get(base, headers=owner).json()) == 1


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
        assert client.get("/metrics", headers=viewer).status_code == 403
        scraped = client.get("/metrics", headers=owner)
        assert scraped.status_code == 200 and "sanetrade_queue_due " in scraped.text
        assert "sanetrade_collector_disconnected " in scraped.text
        assert unknown not in scraped.text and "owner" not in scraped.text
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

        pilot = {**body, "id": str(uuid4()), "sampler": "optuna_grid", "candidates": 100}
        from services.api import optuna_pilot

        assert client.post(route, json=pilot, headers=viewer).status_code == 403
        assert (
            client.post(route, json={**pilot, "candidates": 101}, headers=owner).status_code == 422
        )
        if optuna_pilot.runtime():
            assert client.post(route, json=pilot, headers=owner).status_code == 201
            assert (
                client.post(
                    route, json={**pilot, "sampler": "sequential"}, headers=owner
                ).status_code
                == 409
            )
            url = route + "/" + pilot["id"]
            assert work_step(engine)
            partial = client.get(url + "/landscape", headers=owner).json()["points"]
            assert len(partial) == 25
            assert client.post(url + "/cancel", headers=owner).json()["status"] == "cancelled"
            assert not work_step(engine)
            assert client.post(url + "/resume", headers=owner).json()["position"] == 25
            for expected in (50, 75, 100):
                assert work_step(engine)
                complete = client.get(url + "/landscape", headers=owner).json()["points"]
                assert complete[:25] == partial
                assert len(complete) == len({p["index"] for p in complete}) == expected
            assert not work_step(engine)
            assert client.post(route, json=pilot, headers=owner).json()["status"] == "done"

            def group(flag):
                return {
                    "combine": "all",
                    "conditions": [{"kind": "structure", "flag": flag, "expected": True}],
                }

            spec = {
                **base,
                "title": "DSL",
                "rules": {"schema_version": 1, "entry": group("bos"), "exit": group("choch")},
            }
            strategy = client.post(address, json=spec, headers=owner).json()
            rows = []
            for i, bid in enumerate([100, 101, 110, 115, 130, 140]):
                at = f"2026-03-16T00:0{i}:00Z"
                rows.append(
                    dict(
                        provenance="SYNTHETIC",
                        closed_at=at,
                        available_at=at,
                        structure=dict(bos=i == 0, choch=i == 4),
                        metrics=dict(close_ticks=bid, spread_ticks=1, atr_ticks=5),
                    )
                )
            experiment = dict(
                side="LONG",
                tape=dict(through=rows[-1]["available_at"], bars=rows),
                slip_each=0,
                fee_hundredths_each=1,
                max_deviation=9,
                reward_atr=2,
            )
            sweep = {
                **pilot,
                "id": str(uuid4()),
                "strategy_id": strategy["id"],
                "sampler": "optuna_rules",
                "candidates": 20,
                "experiment": experiment,
            }
            assert client.post(route, json=sweep, headers=viewer).status_code == 403
            assert client.post(route, json=sweep, headers=owner).status_code == 201
            assert client.post(route, json=sweep, headers=owner).status_code == 201
            drift = {**sweep, "experiment": {**experiment, "fee_hundredths_each": 2}}
            assert client.post(route, json=drift, headers=owner).status_code == 409
            url = route + "/" + sweep["id"]
            assert work_step(engine)
            partial = client.get(url + "/landscape", headers=owner).json()["points"]
            assert len(partial) == 5
            assert client.post(url + "/cancel", headers=owner).json()["status"] == "cancelled"
            assert not work_step(engine)
            assert client.post(url + "/resume", headers=owner).json()["position"] == 5
            for _ in range(3):
                assert work_step(engine)
            final = client.get(url + "/landscape", headers=owner).json()["points"]
            assert partial == final[:5] and sorted(r["index"] for r in final) == list(range(1, 21))
            assert len({r["fixed_net_r"] for r in final}) == 1
            assert len({r["atr_net_r"] for r in final}) > 1
            assert (
                client.get(url + "/report/json", headers=owner).json()["objective"]
                == "SUM_SETTLED_R_REQUIRE_ALL_SETTLED"
            )

        else:
            assert client.post(route, json=pilot, headers=owner).status_code == 503

        queued = {**body, "id": str(uuid4()), "candidates": 51}
        assert client.post(route, json=queued, headers=owner).status_code == 201
        assert [work_step(engine) for _ in range(4)] == [True, True, True, False]
        completed = client.get(route, headers=owner).json()
        assert next(row for row in completed if row["id"] == queued["id"])["position"] == 51
        with engine.connect() as conn:
            checkpoints = conn.scalars(
                text("""
                SELECT payload FROM audit_events WHERE action='workspace.run.checkpoint'
                  AND payload->>'id'=:id ORDER BY chain_index
                """),
                {"id": queued["id"]},
            ).all()
            assert [i for row in checkpoints for i in row["tested_indices"]] == list(range(51))
            assert len({row["input_sha256"] for row in checkpoints}) == 1

        assert (
            client.post("/v1/workspace/ai/runs", json={"panel": "live"}, headers=viewer).status_code
            == 403
        )
        live = client.post("/v1/workspace/ai/runs", json={"panel": "live"}, headers=owner).json()
        lab = client.post("/v1/workspace/ai/runs", json={"panel": "research"}, headers=owner).json()
        assert live["rounds"] == 2 and live["agreement"] == "disagreement"
        assert len({record["role"] for item in (live, lab) for record in item["records"]}) == 16
        assert len(client.get("/v1/workspace/ai/runs", headers=viewer).json()) == 2

        catalog = client.get("/v1/workspace/ai/registry", headers=owner).json()
        assert len(catalog) == 1 and catalog[0]["provider"] == "MOCK"
        assert len({p["role"] for p in catalog[0]["prompts"]}) == 16
        assert {p["sha256"] for p in catalog[0]["prompts"]} == {
            r["prompt_digest"] for x in (live, lab) for r in x["records"]
        }
        abstain = client.post(
            "/v1/workspace/ai/runs",
            json={"panel": "research", "scenario": "missing_evidence"},
            headers=owner,
        ).json()
        assert abstain["decision"] == "ABSTAIN" and not abstain["records"] and abstain["inactive"]
        assert (
            client.post(
                "/v1/workspace/ai/runs",
                json={"panel": "research", "provider": "external"},
                headers=owner,
            ).status_code
            == 422
        )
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

        from uuid import UUID

        from fastapi import HTTPException

        from services.api.accounts import _active_research_signal
        from services.api.workspace_signals import SignalDocument, publish

        with engine.begin() as conn:
            old = SignalDocument.model_validate(
                dict(
                    contract,
                    available_at=now - timedelta(hours=2),
                    expires_at=now - timedelta(hours=1),
                )
            )
            expired = publish(conn, old, now - timedelta(minutes=90))
            for key in (UUID(original["id"]), expired.id):
                with pytest.raises(HTTPException) as exc:
                    _active_research_signal(conn, key)
                assert exc.value.status_code == 409
            assert _active_research_signal(conn, UUID(listing[0]["id"]))[0].entry_ticks == 105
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
    lifted = BoxVersion(2, "DOWN", 40, 80, Decimal(60), Decimal(65), later, 2)
    events = (
        StructureEvent(1, "a" * 64, now, "BOX_CREATED", 3, "DOWN", temp),
        StructureEvent(2, "b" * 64, later, "BOX_INVALIDATED", 5, "DOWN", invalid),
        StructureEvent(3, "c" * 64, later, "LIFT", 3, "DOWN", lifted),
    )
    with engine.begin() as conn:
        append_structure(conn, replay_id, events)
        append_structure(conn, replay_id, events)
        first = box_as_of(conn, replay_id, 1, now)
        newer = box_as_of(conn, replay_id, 2, later)
        assert first["status"] == "TEMP" and first["initial_midpoint"] == "65"
        assert newer["prior_midpoint"] == "65" and newer["initial_midpoint"] == "60"
        assert newer["lower"] == 40 and newer["upper"] == 80
        assert box_as_of(conn, replay_id, 2, now) is None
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
        with pytest.raises(ValueError, match="preregistered"):
            record_trial(conn, uuid4(), uuid4(), key, "manual", trial)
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


def test_member_research_tenants_and_write_permissions(database, monkeypatch, tmp_path):
    settings, engine, _ = database
    owner_file = tmp_path / "synthetic-owner.json"
    seed, salt = secrets.token_bytes(20), secrets.token_bytes(16)
    credential = secrets.token_urlsafe(24)
    owner_file.write_text(
        json.dumps(
            {
                "identities": [
                    {
                        "login": "fixture-owner",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": password_verifier(credential, salt),
                        "totp": b32encode(seed).decode(),
                    }
                ]
            }
        )
    )
    owner_file.chmod(0o600)
    settings = settings.model_copy(
        update={
            "auth_file": owner_file,
            "auth_counter_file": tmp_path / "counter",
            "managed_accounts": True,
            "owner_research_chart_root": tmp_path / "synthetic-archive",
            "rate_limit": 200,
        }
    )
    monkeypatch.setattr("services.api.main.connect", lambda settings: engine)
    app = make_app(settings)
    base = "/v1/workspace"
    draft = {"title": "Synthetic draft", "spread_ticks": 1, "fee_minor": 1, "atr_ticks": 3}
    with TestClient(app) as client:
        response = client.post(
            "/v1/auth/login",
            json={
                "login": "fixture-owner",
                "password": credential,
                "code": totp_value(seed, int(time()) // 30),
            },
        )
        assert response.status_code == 200
        owner = {"Authorization": "Bearer " + response.json()["access_token"]}
        store = app.state.accounts
        assert (
            client.put(
                "/v1/auth/roles/delegated",
                headers=owner,
                json={
                    "permissions": ["strategy_write", "backtest_execute", "ai_execute", "scanner"],
                },
            ).status_code
            == 204
        )

        def member(login, role):
            initial, personal = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
            activation = store.create(login, login, "", role, initial, "fixture-owner")
            challenge, uri = store.begin(login, initial, personal, activation)
            from base64 import b32decode
            from urllib.parse import parse_qs, urlparse

            member_seed = b32decode(parse_qs(urlparse(uri).query)["secret"][0])
            recovery = store.finish(login, challenge, totp_value(member_seed, int(time()) // 30))
            result = client.post(
                "/v1/auth/login",
                json={
                    "login": login,
                    "password": personal,
                    "code": recovery[0],
                },
            )
            assert result.status_code == 200
            return {"Authorization": "Bearer " + result.json()["access_token"]}

        first, second = member("first", "delegated"), member("second", "delegated")
        viewer = member("restricted", "analyst")
        researcher = member("backtest-user", "backtest-researcher")
        archived = base + "/historical-coverage?start=2026-03-16&end=2026-03-16"
        coverage = client.get(archived, headers=researcher)
        assert coverage.status_code == 200 and coverage.json()["h4_candles"] == 0
        assert not coverage.json()["dated_commission_available"]
        monkeypatch.setattr("services.api.workspace.optuna_pilot.runtime", lambda: object())
        assert client.get(base + "/runs/pilot", headers=researcher).json()["rules"] is True
        assert client.get(base + "/runs/pilot", headers=first).json()["rules"] is False
        assert client.get(archived, headers=first).status_code == 403
        assert client.get(archived, headers=viewer).status_code == 403
        assert client.get(base + "/owner-workshop/review", headers=researcher).status_code == 403
        assert client.get("/v1/sms/settings", headers=researcher).status_code == 403
        assert client.get("/v1/auth/users", headers=researcher).status_code == 403
        assert client.get("/v1/operations/health", headers=first).status_code == 403
        assert client.get("/v1/operations/health", headers=owner).json()["queue"]["due"] == 0
        now = datetime.now(UTC)
        observation = client.post(
            base + "/signals",
            headers=owner,
            json={
                "side": "LONG",
                "entry_ticks": 120,
                "stop_ticks": 100,
                "target_ticks": 150,
                "available_at": (now - timedelta(seconds=1)).isoformat(),
                "expires_at": (now + timedelta(minutes=3)).isoformat(),
            },
        )
        assert observation.status_code == 201
        book = base + "/signals/" + observation.json()["id"] + "/paper"
        quote = {
            "request_id": str(uuid4()),
            "prior_position": 0,
            "bid": 119,
            "ask": 120,
            "provenance": "SYNTHETIC",
            "terms": {
                "decision": "REJECT",
                "atr_ticks": 4,
                "max_deviation": 0,
                "slip_ticks": 0,
                "fee_hundredths": 1,
            },
        }
        assert client.get(book, headers=first).status_code == 403
        assert client.post(book, headers=second, json=quote).status_code == 403
        start = client.post(book, headers=owner, json=quote)
        assert start.status_code == 200
        assert client.post(book, headers=owner, json=quote).json() == start.json()
        assert client.post(book, headers=owner, json={**quote, "bid": 118}).status_code == 409
        assert (
            client.post(book, headers=owner, json={**quote, "request_id": str(uuid4())}).status_code
            == 409
        )
        assert (
            client.post(
                book, headers=owner, json={**quote, "provenance": "UNVERIFIED_DST"}
            ).status_code
            == 422
        )

        def step(position, bid):
            return client.post(
                book,
                headers=owner,
                json=dict(
                    request_id=str(uuid4()),
                    prior_position=position,
                    bid=bid,
                    ask=bid + 1,
                    provenance="SYNTHETIC",
                ),
            )

        second_step = step(1, 130).json()
        assert {t["portfolio"]: t["reason"] for t in second_step["trades"]} == {
            "FIXED": "OPEN",
            "ATR": "TARGET",
        }
        final = step(2, 98).json()
        assert final["closed"] and final["position"] == 3
        assert [t["reason"] for t in final["trades"]] == ["STOP", "TARGET"]
        assert step(3, 105).status_code == 409
        recovered = client.get(book, headers=owner).json()
        assert recovered == [final, second_step, start.json()]
        with pytest.raises(DBAPIError, match="Paper ledger exists"):
            database[2]("base")
        assert client.get(book, headers=owner).json() == recovered
        proof_url = "/v1/auth/research-proofs"
        issue = {
            "signal_id": observation.json()["id"],
            "ttl_seconds": 60,
            "max_deviation_ticks": 3,
            "owner_password": credential,
            "owner_code": totp_value(seed, int(time()) // 30 + 1),
        }
        assert client.post(proof_url + "/issue", json=issue, headers=first).status_code == 403
        result = client.post(proof_url + "/issue", json=issue, headers=owner)
        assert result.status_code == 201
        acknowledgment = {
            "signal_id": issue["signal_id"],
            "token": result.json()["token"],
            "observed_ticks": 123,
        }
        assert (
            client.post(proof_url + "/consume", json=acknowledgment, headers=second).status_code
            == 403
        )
        deviation = client.post(
            proof_url + "/consume",
            json={**acknowledgment, "observed_ticks": 124},
            headers=owner,
        )
        assert (deviation.status_code, deviation.json()["detail"]) == (
            409,
            "research_proof_unavailable",
        )
        assert (
            client.post(proof_url + "/consume", json=acknowledgment, headers=owner).status_code
            == 204
        )
        assert (
            client.post(proof_url + "/consume", json=acknowledgment, headers=owner).status_code
            == 409
        )
        listing_url = base + "/signals"
        assert client.get(listing_url, headers=first).json() == []
        shared = {
            "side": "LONG",
            "entry_ticks": 121,
            "stop_ticks": 100,
            "target_ticks": 150,
            "available_at": (now - timedelta(seconds=1)).isoformat(),
            "expires_at": (now + timedelta(minutes=3)).isoformat(),
            "share_scanner": True,
            "supersedes": observation.json()["id"],
        }
        assert client.post(listing_url, json=shared, headers=first).status_code == 403
        published = client.post(listing_url, json=shared, headers=owner)
        assert published.status_code == 201
        stale_proof = client.post(proof_url + "/consume", json=acknowledgment, headers=owner)
        assert (stale_proof.status_code, stale_proof.json()["detail"]) == (
            409,
            "research_signal_inactive",
        )
        filtered = client.get(listing_url, headers=first)
        assert [x["id"] for x in filtered.json()] == [published.json()["id"]]
        assert observation.json()["id"] not in filtered.text
        assert len(client.get(listing_url, headers=owner).json()) == 2
        assert client.post(base + "/strategies", json=draft, headers=viewer).status_code == 403
        created = client.post(base + "/strategies", json=draft, headers=first)
        assert created.status_code == 201
        key = created.json()["id"]
        assert client.get(base + "/strategies", headers=second).json() == []
        assert client.get(base + "/strategies", headers=owner).json() == []
        assert (
            client.post(
                base + "/strategies",
                json={**draft, "parent_id": key},
                headers=second,
            ).status_code
            == 404
        )
        predicate = {
            "combine": "all",
            "conditions": [{"kind": "structure", "flag": "bos", "expected": True}],
        }
        with_rules = {
            **draft,
            "rules": {"schema_version": 1, "entry": predicate, "exit": predicate},
        }
        private = client.post(base + "/strategies", json=with_rules, headers=first).json()
        endpoint = base + "/strategies/" + private["id"] + "/experiment"
        at = "2026-03-16T00:00:00Z"
        check = dict(
            tape={
                "through": at,
                "bars": [
                    dict(
                        provenance="SYNTHETIC",
                        closed_at=at,
                        available_at=at,
                        structure={"bos": True},
                        metrics={"close_ticks": 100, "spread_ticks": 2, "atr_ticks": 4},
                    )
                ],
            },
            side="LONG",
            max_deviation=2,
            slip_each=0,
            fee_hundredths_each=1,
            reward_atr=2,
        )
        manual = client.post(endpoint, json=check, headers=first)
        assert manual.status_code == 200
        assert client.post(endpoint, json=check, headers=second).status_code == 404
        assert client.post(endpoint, json=check, headers=viewer).status_code == 403
        with engine.connect() as conn:
            manual_events = conn.scalars(
                text("SELECT payload FROM audit_events WHERE action='workspace.trial.manual'")
            ).all()
            assert [e["fingerprint"] for e in manual_events] == [manual.json()["fingerprint"]]
            assert manual_events[0]["strategy"] == private["id"]
            assert manual_events[0]["provenance"] == "SYNTHETIC"
            assert manual_events[0]["researcher"]
        assert (
            client.post(
                endpoint.replace("/experiment", "/history"), json={}, headers=first
            ).status_code
            == 403
        )
        payload = {
            "id": str(uuid4()),
            "strategy_id": key,
            "seed": 1,
            "mode": "replay",
            "candidates": 1,
        }
        assert client.post(base + "/runs", json=payload, headers=second).status_code == 404
        assert (
            client.post(base + "/runs", json={**payload, "mode": "grid"}, headers=first).status_code
            == 403
        )
        run = client.post(base + "/runs", json=payload, headers=first)
        assert run.status_code == 201
        run_id = run.json()["id"]
        assert client.post(base + "/runs", json=payload, headers=first).json()["id"] == run_id
        for action in ("cancel", "resume", "process"):
            assert client.post(f"{base}/runs/{run_id}/{action}", headers=second).status_code == 404
        assert client.get(f"{base}/runs/{run_id}/report/json", headers=second).status_code == 404
        assert client.get(f"{base}/runs/{run_id}/landscape", headers=second).status_code == 404
        assert client.get(base + "/runs", headers=owner).json() == []
        assert work_step(engine)
        report = client.get(f"{base}/runs/{run_id}/report/json", headers=first)
        assert report.status_code == 200 and report.json()["provenance"] == "SYNTHETIC"

        own_draft = client.post(base + "/strategies", json=with_rules, headers=researcher)
        assert own_draft.status_code == 201
        created_id = own_draft.json()["id"]
        assert client.get(base + "/strategies", headers=second).json() == []
        study = {
            "start": "2026-03-16",
            "end": "2026-03-16",
            "capital": "1000",
            "run_count": 5,
            "spread_ticks": 0,
            "spread_basis": "OBSERVED",
            "slippage_ticks": 0,
            "commission_per_lot_side": "0",
            "smoothing": "wilder",
            "entry_window_seconds": 120,
            "max_entry_ticks": 5,
        }
        trial = {
            "id": str(uuid4()),
            "strategy_id": created_id,
            "seed": 1,
            "mode": "replay",
            "sampler": "historical_research",
            "candidates": 1,
        }
        runs = base + "/runs"
        assert (
            client.post(
                runs,
                headers=researcher,
                json={
                    **trial,
                    "historical_study": {**study, "commission_basis": "DATED_XCHIEF"},
                },
            ).json()["detail"]
            == "historical_account_costs_owner_only"
        )
        queued = client.post(runs, headers=researcher, json={**trial, "historical_study": study})
        assert queued.status_code == 201
        historical_id = queued.json()["id"]
        comparison = {
            **trial,
            "id": str(uuid4()),
            "mode": "grid",
            "sampler": "optuna_history",
            "candidates": 4,
            "historical_study": {**study, "fixed_semantics": "ABSOLUTE_PRICE_V1"},
        }
        assert client.post(runs, headers=first, json=comparison).status_code == 403
        assert (
            client.post(runs, headers=researcher, json={**comparison, "candidates": 5}).status_code
            == 422
        )
        assert (
            client.post(
                runs,
                headers=researcher,
                json={
                    **comparison,
                    "historical_study": {**comparison["historical_study"], "end": "2026-03-17"},
                },
            ).status_code
            == 422
        )
        assert client.get(runs, headers=second).json() == []
        archive = tmp_path / "synthetic-archive"
        day = archive / "xchief-h4-native/XAUUSD.p/H4/2026-03-16"
        day.mkdir(parents=True)
        snapshot = json.dumps(
            {
                "provenance": "XCHIEF_NATIVE_H4",
                "symbol": "XAUUSD.p",
                "time_basis": "UNVERIFIED_DST",
                "input_sha256": [sha256(b"synthetic archive fixture").hexdigest()],
                "quality": "BROKER_H4_UNVERIFIED_DST",
                "candles": [
                    {
                        "time": 1773619200 + 14400 * index,
                        "open": 9,
                        "high": 12,
                        "low": 8,
                        "close": 10,
                    }
                    for index in range(2)
                ],
            }
        ).encode()
        (day / (sha256(snapshot).hexdigest() + ".json")).write_bytes(snapshot)
        periods = client.get("/v1/data/periods", headers=researcher)
        assert periods.status_code == 200 and periods.json()["native_h4_dates"] == ["2026-03-16"]
        assert periods.json()["canonical_configured"] is False
        assert client.get("/v1/data/periods", headers=first).status_code == 403
        assert work_step(engine, archive)
        historical_result = client.get(
            f"{runs}/{historical_id}/historical-report", headers=researcher
        )
        assert historical_result.status_code == 200
        assert historical_result.json()["execution"] == "STRUCTURAL_ONLY"
        assert historical_result.json()["provenance"] == "RESEARCH_UNVERIFIED"
        grid = client.post(runs, headers=researcher, json=comparison)
        assert grid.status_code == 201
        key = grid.json()["id"]
        assert grid.json()["provenance"] == "RESEARCH_UNVERIFIED"
        assert client.post(runs, headers=researcher, json=comparison).json()["id"] == key
        assert client.get(f"{runs}/{key}/landscape", headers=researcher).status_code == 409
        assert client.get(f"{runs}/{key}/report/json", headers=second).status_code == 404
        assert client.post(f"{runs}/{key}/cancel", headers=second).status_code == 404
        assert client.post(f"{runs}/{key}/cancel", headers=researcher).status_code == 200
        assert client.post(f"{runs}/{key}/resume", headers=researcher).status_code == 200
        grid_plan = {
            "choices": [
                {"smoothing": s, "gap_policy": g}
                for s in ("sma_tr", "wilder")
                for g in ("ignore", "require_body_cross")
            ],
            "fronts": {"FIXED": [], "ATR_A": [], "ATR_B": []},
        }
        monkeypatch.setattr(
            "services.api.workspace.optuna_pilot.pilot_section",
            lambda _: json.dumps(grid_plan).encode(),
        )
        assert work_step(engine, archive)
        stopped = client.get(runs, headers=researcher).json()[0]
        assert (
            stopped["status"] == "failed"
            and stopped["failure_reason"] == "unqualified_or_changed_window"
        )
        assert stopped["position"] == 0 and stopped["grid_rows"] is None
        for fmt in ("csv", "xlsx", "json"):
            path = f"{runs}/{historical_id}/report/{fmt}"
            assert client.get(path, headers=researcher).status_code == 200
            assert client.get(path, headers=second).status_code == 404
        assert (
            client.post(base + "/ai/runs", headers=first, json={"panel": "live"}).status_code == 403
        )
        assert (
            client.post(base + "/ai/runs", headers=first, json={"panel": "research"}).status_code
            == 201
        )
        assert client.get(base + "/ai/runs", headers=second).json() == []
        assert len(client.get(base + "/ai/runs", headers=first).json()) == 1
        assert (
            client.put(
                "/v1/auth/roles/delegated",
                headers=owner,
                json={
                    "permissions": ["strategies"],
                },
            ).status_code
            == 204
        )
        assert client.get(base + "/strategies", headers=first).status_code == 403


def test_0011_rollback_refuses_member_data_and_keeps_scope(database):
    _, engine, migrate = database
    key = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO workspace_member_strategies(owner_login,id,spec) "
                "VALUES ('synthetic-member',:key,'{}')"
            ),
            {"key": key},
        )
    with pytest.raises(DBAPIError, match="Member research exists"):
        migrate("base")
    with engine.connect() as conn:
        assert (
            conn.scalar(text("SELECT version_num FROM alembic_version")) == "0013_invite_feedback"
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM workspace_scoped_strategies "
                    "WHERE owner_login IS NULL AND id=:key"
                ),
                {"key": key},
            )
            == 0
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM workspace_scoped_strategies "
                    "WHERE owner_login='synthetic-member' AND id=:key"
                ),
                {"key": key},
            )
            == 1
        )


def test_0011_rollback_rechecks_after_inflight_member_write(database):
    """The emptiness check must see a commit that was pending when downgrade began."""
    _, engine, _ = database
    key = uuid4()

    def rollback_member_workspace():
        config = Config("alembic.ini")
        with engine.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '10s'"))
            config.attributes["connection"] = conn
            command.downgrade(config, "0010_notification_recipients")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as writer:
            pid = writer.scalar(text("SELECT pg_backend_pid()"))
            writer.execute(
                text(
                    "INSERT INTO workspace_member_strategies(owner_login,id,spec) "
                    "VALUES ('synthetic-member',:key,'{}')"
                ),
                {"key": key},
            )
            future = pool.submit(rollback_member_workspace)
            for _ in range(250):
                if writer.scalar(
                    text(
                        "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE NOT granted "
                        "AND :pid = ANY(pg_blocking_pids(pid)))"
                    ),
                    {"pid": pid},
                ):
                    break
                if future.done():
                    future.result()
                sleep(0.02)
            else:
                pytest.fail("Downgrade did not wait for the active writer")
        with pytest.raises(DBAPIError, match="Member research exists"):
            future.result(timeout=12)
    with engine.connect() as conn:
        assert (
            conn.scalar(text("SELECT version_num FROM alembic_version")) == "0013_invite_feedback"
        )
        assert (
            conn.scalar(
                text("SELECT owner_login FROM workspace_scoped_strategies WHERE id=:key"),
                {"key": key},
            )
            == "synthetic-member"
        )


def test_security_notification_outbox_projects_only_sanitized_recent_events(database):
    from services.api.notification_security import recent_security, record_security

    _, engine, _ = database
    record_security(engine, "SECURITY_PASSWORD_CHANGED")
    record_security(engine, "SECURITY_LOGIN")
    with engine.begin() as conn:
        append_event(conn, "unrelated", {"sensitive_fixture": True})
        assert first_invalid_index(conn) is None
        rows = conn.execute(
            text("SELECT actor_id,payload FROM audit_events WHERE action=:action"),
            {"action": "workspace.notification.security"},
        ).all()
        assert {frozenset(row.payload) for row in rows} == {frozenset({"kind"})}
        assert all(row.actor_id is None for row in rows)
    now = datetime.now(UTC)
    first = recent_security(engine, now)
    assert {kind for _, kind in first} == {"SECURITY_PASSWORD_CHANGED", "SECURITY_LOGIN"}
    assert recent_security(engine, now) == first
    assert recent_security(engine, now + timedelta(minutes=5)) == ()


def test_autopsy_candidate_requires_frozen_plan_and_never_reuses_source(database):
    from services.api.trial_ledger import AutopsyPreregistration, EvidenceWindow

    _, engine, _ = database
    as_of = datetime(2026, 12, 12, tzinfo=UTC)
    source = "a" * 64
    origin = EvidenceWindow(
        starts_at=as_of - timedelta(days=2), ends_at=as_of - timedelta(days=1), sources={source}
    )
    plan = AutopsyPreregistration(
        origin=origin,
        registered_at=as_of,
        evaluation_from=as_of + timedelta(days=1),
        evaluation_scope="FORWARD_NON_HOLDOUT",
    )
    hypothesis = Hypothesis(
        provenance="SYNTHETIC",
        statement="Test a new causal feature",
        objective="Synthetic expectancy",
        dataset_sha256=source,
        evaluation_policy_sha256="b" * 64,
        autopsy=plan,
    )
    trial = Trial(
        fold="forward", stage="oos", seed=1, code_sha256="c" * 64, parameter_sha256="d" * 64
    )
    evaluation = EvidenceWindow(
        starts_at=plan.evaluation_from,
        ends_at=plan.evaluation_from + timedelta(days=1),
        sources={"e" * 64, "f" * 64},
    )
    actor, other, key = uuid4(), uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users(id, login) VALUES(:id, 'synthetic-autopsy')"), {"id": actor}
        )
        preregister(conn, key, actor, hypothesis)
        for rejected in (
            trial,
            trial.model_copy(update={"forward_evidence": origin}),
            trial.model_copy(
                update={"forward_evidence": evaluation.model_copy(update={"sources": {source}})}
            ),
        ):
            with pytest.raises(ValueError, match="fresh forward"):
                record_trial(conn, uuid4(), actor, key, "manual", rejected)
        with pytest.raises(ValueError, match="preregistered"):
            record_trial(conn, uuid4(), other, key, "manual", trial)
        accepted = trial.model_copy(update={"forward_evidence": evaluation})
        identity = record_trial(conn, uuid4(), actor, key, "manual", accepted)
        assert identity == record_trial(conn, uuid4(), actor, key, "manual", accepted)


def test_synthetic_baseline_contest_records_every_replay_without_promotion(database):
    from services.api.baseline_ledger import registered_contest

    _, engine, _ = database
    key, analyst = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users(id, login) VALUES(:id, 'contest')"), {"id": analyst})

    report = registered_contest(engine, key, analyst, seed=247, repetitions=3, extended=True)
    draws = report["matched_entry_null"]
    expected = len(report["baseline_summaries"]) + sum(len(rows) for rows in draws.values())
    assert report["n_trials"] == expected
    assert report["decision"] == "NO_CANDIDATE" and report["n_eff"] is None
    assert (
        registered_contest(engine, key, analyst, seed=247, repetitions=3, extended=True) == report
    )
    with pytest.raises(ValueError, match="immutable"):
        registered_contest(engine, key, analyst, seed=247, repetitions=4, extended=True)
    with engine.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM research_trials WHERE hypothesis=:key AND mode='manual'"
                ),
                {"key": key},
            )
            == expected
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM research_trials WHERE hypothesis=:key AND "
                    "details->>'stage' <> 'train'"
                ),
                {"key": key},
            )
            == 0
        )

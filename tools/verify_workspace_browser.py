"""Playwright against real TOTP and PostgreSQL in a disposable, loopback-only fixture."""

import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep, time
from uuid import uuid4

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from services.api.auth import password_verifier, totp_value
from services.api.main import make_app
from services.api.settings import Settings


def verify() -> int:
    url = make_url(os.environ["SANETRADE_TEST_DATABASE_URL"])
    if url.host not in ("localhost", "127.0.0.1") or url.get_backend_name() != "postgresql":
        raise ValueError("A disposable loopback PostgreSQL instance is required")
    static = Path(os.environ.get("SANETRADE_BROWSER_WEB_DIST", "apps/web/dist")).resolve(
        strict=True
    )
    if not (static / "index.html").is_file():
        raise ValueError("Build the web panel before testing")
    schema = f"browser_{uuid4().hex}"
    engine = create_engine(url, hide_parameters=True)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        scope = url.update_query_dict({"options": f"-csearch_path={schema}"})
        fixture_db = create_engine(scope, hide_parameters=True)
        try:
            with fixture_db.begin() as conn:
                config = Config("alembic.ini")
                config.attributes["connection"] = conn
                command.upgrade(config, "head")
        finally:
            fixture_db.dispose()
        with TemporaryDirectory(prefix="sanetrade-browser-") as directory:
            return _browser(scope.render_as_string(hide_password=False), Path(directory), static)
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


def _browser(url: str, folder: Path, static: Path) -> int:
    worker_only = os.environ.get("SANETRADE_BROWSER_WORKER_ONLY") == "1"
    seed, salt = secrets.token_bytes(20), secrets.token_bytes(16)
    sample = secrets.token_urlsafe(24)
    auth_file = folder / "fixture.json"
    descriptor = os.open(auth_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(
            {
                "identities": [
                    {
                        "login": "browser-fixture",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": password_verifier(sample, salt),
                        "totp": base64.b32encode(seed).decode(),
                    }
                ]
            },
            stream,
        )
    chart_root = folder / "research"
    chart_day = chart_root / "xchief-h4-native" / "XAUUSD.p" / "H4" / "2026-03-16"
    chart_day.mkdir(parents=True)
    sample_data = json.dumps(
        {
            "provenance": "XCHIEF_NATIVE_H4",
            "symbol": "XAUUSD.p",
            "time_basis": "UNVERIFIED_DST",
            "input_sha256": ["b" * 64],
            "quality": "BROKER_H4_UNVERIFIED_DST",
            "candles": [{"time": 1773619200, "open": 9, "high": 12, "low": 8, "close": 10}],
        }
    ).encode()
    (chart_day / (hashlib.sha256(sample_data).hexdigest() + ".json")).write_bytes(sample_data)
    next_day = chart_day.with_name("2026-03-17")
    next_day.mkdir()
    more = json.loads(sample_data)
    more["candles"] = [
        {
            "time": 1773705600 + i * 14400,
            "open": [9, 10, 12, 11, 15, 13][i],
            "high": 12 + i,
            "low": 8 + i,
            "close": [10, 12, 11, 14, 13, 16][i],
        }
        for i in range(6)
    ]
    content = json.dumps(more).encode()
    (next_day / (hashlib.sha256(content).hexdigest() + ".json")).write_bytes(content)
    selected_archive = os.environ.get("SANETRADE_BROWSER_ARCHIVE_ROOT")
    if selected_archive:
        chart_root = Path(selected_archive).resolve(strict=True)
    notice = uuid4()
    history = folder / "notifications.json"
    history.write_text(
        json.dumps(
            {
                "records": [],
                "details": [
                    {
                        "channel": "bale",
                        "incident": "TRANSFER_STALE",
                        "state": "sent",
                        "attempts": 1,
                        "detail_id": str(notice),
                        "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app = make_app(
        Settings(
            database_url=url,
            auth_file=auth_file,
            auth_counter_file=folder / "counter",
            static_dir=static,
            owner_research_chart_root=chart_root,
            managed_accounts=True,
            notification_detail_links_enabled=True,
            notification_history_file=history,
            project_progress_file=(
                Path(os.environ["SANETRADE_BROWSER_PROJECT_REGISTRY"]).resolve(strict=True)
                if os.environ.get("SANETRADE_BROWSER_PROJECT_REGISTRY")
                else None
            ),
            research_worker_only=worker_only,
            # One loopback peer runs installation, owner, and analyst actions in one minute.
            rate_limit=300,
        )
    )
    if os.environ.get("SANETRADE_MOBILE_PILOT") == "1":
        # Synthetic SMS sink limited to this disposable, loopback-only process.
        from services.api import sms_mobile, sms_signin
        from services.api.sms_console import RequestedUses, StoredSettings, Templates
        from services.api.sms_provider import Receipt

        config = app.state.settings
        config.sms_external_writes_enabled = True
        config.sms_mobile_verification_enabled = True
        config.sms_sign_in_enabled = True
        fixture = StoredSettings(
            username="fixture-only",
            api_key=secrets.token_urlsafe(24),
            templates=Templates(verify_mobile=635762, sign_in=635761),
            requested=RequestedUses(sign_in=True),
        )

        def fake_settings(_):
            return 1, fixture

        class LocalSink:
            def __init__(self, *args):
                pass

            def send_pattern(self, mobile, body_id, parameters):
                if mobile != "+989123456789" or body_id not in {635761, 635762}:
                    raise RuntimeError("Unexpected synthetic SMS destination")
                with (folder / f"fixture-{body_id}").open("x", encoding="ascii") as output:
                    output.write(parameters[0])
                return Receipt(body_id)

        for service in (sms_mobile, sms_signin):
            service._current = fake_settings
            service.MeliPayamak = LocalSink

    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        worker: subprocess.Popen[bytes] | None = None
        try:
            for _ in range(300):
                if server.started or not thread.is_alive():
                    break
                sleep(0.05)
            if not server.started:
                raise RuntimeError("Browser fixture failed to bind")
            spec = "workspace.spec.ts"
            if worker_only:
                spec = "historical-worker.spec.ts" if selected_archive else "owner-worker.spec.ts"
                worker = subprocess.Popen(
                    [sys.executable, "-m", "services.api.research_worker"],
                    env={
                        **os.environ,
                        "SANETRADE_DATABASE_URL": url,
                        "SANETRADE_OWNER_RESEARCH_CHART_ROOT": str(chart_root),
                    },
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            elif os.environ.get("SANETRADE_ROUTE_GALLERY") == "1":
                spec = "route-gallery.spec.ts"
            elif os.environ.get("SANETRADE_SCREEN_DIR"):
                spec = "terminal.spec.ts"
            return subprocess.run(
                [
                    shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm",
                    "--prefix",
                    "apps/web",
                    "test",
                    "--",
                    spec,
                ],
                env={
                    **os.environ,
                    "SANETRADE_SYNTHETIC_INBOX": str(folder),
                    "SANETRADE_WORKSPACE_TEST_URL": f"http://127.0.0.1:{port}",
                    "SANETRADE_WORKSPACE_FIXTURE_PASSWORD": sample,
                    "SANETRADE_WORKSPACE_NOTIFICATION_ID": str(notice),
                    "SANETRADE_WORKSPACE_FIXTURE_CODE": totp_value(seed, int(time()) // 30),
                },
                timeout=210
                if spec == "route-gallery.spec.ts" or os.environ.get("SANETRADE_GRID_CHECK") == "1"
                else 100,
                check=False,
            ).returncode
        finally:
            if worker is not None:
                worker.terminate()
                try:
                    worker.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
            server.should_exit = True
            thread.join(10)


if __name__ == "__main__":
    raise SystemExit(verify())

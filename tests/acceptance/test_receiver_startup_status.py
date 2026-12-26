"""Use a synthetic persisted checkpoint to exercise the receiver startup entry point."""

import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from infra import raw_replication as receiver
from services.api.capture_status import read_capture_status


def test_startup_projects_prior_transfer_as_stale(tmp_path, monkeypatch):
    observed = datetime(2026, 3, 16, 12, tzinfo=UTC)
    persisted = observed.isoformat()
    store = tmp_path / "synthetic.db"
    projection = tmp_path / "status.json"
    with closing(sqlite3.connect(store)) as db, db:
        receiver.initialize(db)
        db.execute(
            "INSERT INTO replication_status VALUES(1,?,?,?,?)",
            (persisted, persisted, "CONNECTED", 5 * 1024**3),
        )

    # Test the real server startup without certificates or network requests.
    monkeypatch.setattr(
        receiver.ssl,
        "SSLContext",
        lambda _protocol: SimpleNamespace(
            load_cert_chain=lambda *_args: None,
            load_verify_locations=lambda **_kwargs: None,
        ),
    )
    monkeypatch.setattr(receiver, "disk_usage", lambda _path: SimpleNamespace(free=5 * 1024**3))
    served = []

    def check_projection(_server):
        state = read_capture_status(projection, observed + timedelta(hours=1))
        assert state.status == "stale"
        assert set(state.reasons) == {"capture_stale", "transfer_stale"}
        assert state.observation is not None
        assert state.observation.transfer_utc == observed
        assert state.observation.capture_utc == observed
        served.append(True)

    monkeypatch.setattr(receiver.Receiver, "serve_forever", check_projection)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "raw_replication",
            "serve",
            "--bind",
            "127.0.0.1",
            "--port",
            "0",
            "--peer",
            "127.0.0.1",
            "--cert",
            "unused",
            "--key",
            "unused",
            "--ca",
            "unused",
            "--client-sha256",
            "0" * 64,
            "--store",
            str(store),
            "--status-file",
            str(projection),
        ],
    )
    receiver.main()
    assert served == [True]

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from mt5_bridge_ro.raw_capture import Spool, Window, next_window


def test_raw_payload_and_cursor_survive_restart(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.sqlite3"
    original = b"\x00same-tick\x00same-tick"
    source: dict[str, object] = {"origin": "SYNTHETIC"}
    spool = Spool(path, 0)
    window = next_window(None, 101, 10, 120)
    assert window == Window(90, 100)
    spool.append(
        source=source,
        received_utc="2026-03-16T15:00:00+00:00",
        status="CAPTURED",
        window=window,
        payload=original,
        row_count=2,
        cursor=window.stop,
    )
    spool.close()

    restarted = Spool(path, 0)
    assert restarted.cursor() == 100
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        restarted.conn.execute("UPDATE observations SET cursor = 0")
    manifest, blob, checksum = restarted.conn.execute(
        "SELECT manifest, payload, sha256 FROM observations"
    ).fetchone()
    assert blob == original
    assert checksum == hashlib.sha256(manifest.encode("utf-8") + b"\0" + blob).hexdigest()
    assert json.loads(manifest)["event_time_utc"] is None
    assert json.loads(manifest)["source_time_status"] == "UNVERIFIED_DST"
    restarted.close()


def test_failure_does_not_skip_backfill(tmp_path: Path) -> None:
    spool = Spool(tmp_path / "synthetic.sqlite3", 0)
    source: dict[str, object] = {"origin": "SYNTHETIC"}
    spool.append(
        source=source, received_utc="2026-03-16T15:00:00+00:00", status="CAPTURED", cursor=100
    )
    window = next_window(spool.cursor(), 550, 10, 120)
    assert window == Window(91, 210)
    spool.append(
        source=source,
        received_utc="2026-03-16T15:00:15+00:00",
        status="SOURCE_ERROR",
        window=window,
    )
    assert next_window(spool.cursor(), 550, 10, 120) == window
    assert next_window(spool.cursor(), 50, 10, 120) == Window(39, 49)
    spool.close()


def test_disk_reserve_refuses_to_open(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.sqlite3"
    with pytest.raises(OSError, match="reserve"):
        Spool(path, 10**20)
    assert not path.exists()


def test_synthetic_heartbeat_has_one_current_row(tmp_path: Path) -> None:
    spool = Spool(tmp_path / "synthetic.sqlite3", 0)
    spool.heartbeat("CONNECTED", "2026-03-16T15:00:00+00:00", 6390)
    spool.heartbeat("DISCONNECTED", "2026-03-16T15:00:15+00:00", 6390)
    assert spool.path.with_suffix(".heartbeat").is_file()
    assert spool.conn.execute("SELECT state FROM collector_health").fetchall() == [
        ("DISCONNECTED",)
    ]
    spool.close()


def test_synthetic_recovery_separates_recent_and_contiguous_ranges(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mt5_bridge_ro import capture_windows as driver

    spool = Spool(tmp_path / "spool.db", 0)
    spool.append(
        source={"origin": "SYNTHETIC"},
        received_utc="2026-03-16T12:00:00+00:00",
        status="CAPTURED",
        cursor=100,
    )
    calls = []

    def record(mt5, spool, source, window, cursor, terminal):
        calls.append((source["lane"], window, cursor))
        return True

    monkeypatch.setattr(driver, "authorize", lambda *_: 1)
    monkeypatch.setattr(driver, "read_window", record)

    class Stop(Exception):
        pass

    def pause(seconds):
        if len(calls) >= 3:
            raise Stop

    monkeypatch.setattr(driver.time, "sleep", pause)
    api = SimpleNamespace(
        initialize=lambda *a, **kw: True, symbol_info_tick=lambda _: SimpleNamespace(time=5000)
    )
    with pytest.raises(Stop):
        driver.capture(api, SimpleNamespace(terminal=tmp_path), spool)
    assert calls == [
        ("recent", Window(4940, 4999), None),
        ("backfill", Window(91, 210), 100),
        ("backfill", Window(91, 210), 100),
    ]
    assert spool.cursor() == 100
    spool.close()


def test_recent_timeout_does_not_starve_recovery(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from mt5_bridge_ro import capture_windows as driver

    spool = Spool(tmp_path / "sample.db", 0)
    spool.append(
        source={"origin": "SYNTHETIC"},
        received_utc="2026-03-16T12:00:00+00:00",
        status="CAPTURED",
        cursor=100,
    )
    calls = []

    def record(mt5, spool, source, window, cursor, terminal):
        calls.append(source["lane"])
        if source["lane"] == "recent":
            raise ConnectionError
        return True

    monkeypatch.setattr(driver, "authorize", lambda *_: 1)
    monkeypatch.setattr(driver, "read_window", record)

    class Stop(Exception):
        pass

    def pause(seconds):
        raise Stop

    monkeypatch.setattr(driver.time, "sleep", pause)
    api = SimpleNamespace(
        initialize=lambda *a, **kw: True, symbol_info_tick=lambda _: SimpleNamespace(time=5000)
    )
    with pytest.raises(Stop):
        driver.capture(api, SimpleNamespace(terminal=tmp_path), spool)
    assert calls == ["recent", "backfill"]
    assert spool.cursor() == 100
    spool.close()

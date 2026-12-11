from copy import deepcopy
from datetime import UTC, datetime
from errno import ENOSPC
from types import SimpleNamespace

import pyarrow as pa
import pytest

from infra.verify_core import verify_config
from packages.data import lake


@pytest.fixture
def config():
    secret = [{"source": "postgres_password"}]
    return {
        "services": {
            "db": {"networks": {"database": {}}, "secrets": secret},
            "api": {
                "user": "10001:10001",
                "read_only": True,
                "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"],
                "ports": [{"host_ip": "127.0.0.1", "published": "8000", "target": 8000}],
                "networks": {"database": {}, "panel": {}},
                "secrets": secret,
            },
        },
        "networks": {
            "database": {"internal": True},
            "panel": {
                "driver_opts": {
                    "com.docker.network.bridge.host_binding_ipv4": "127.0.0.1",
                    "com.docker.network.bridge.enable_ip_masquerade": "false",
                }
            },
        },
    }


@pytest.mark.parametrize("change", ["db-port", "panel-ip", "socket", "ai", "db-routing"])
def test_core_deployment_rejects_exposure(config, change):
    verify_config(config)
    bad = deepcopy(config)
    db, api = bad["services"]["db"], bad["services"]["api"]
    if change == "db-port":
        db["ports"] = [{"target": 5432}]
    elif change == "panel-ip":
        api["ports"][0]["host_ip"] = "0.0.0.0"  # noqa: S104 — rejected fixture
    elif change == "socket":
        api["volumes"] = [{"type": "bind", "source": "/var/run/docker.sock"}]
    elif change == "ai":
        bad["services"]["ai"] = {"secrets": [{"source": "postgres_password"}]}
    elif change == "db-routing":
        bad["networks"]["database"]["internal"] = False
    with pytest.raises(RuntimeError):
        verify_config(bad)


def test_lake_backpressure_and_interrupted_write(tmp_path, monkeypatch):
    stamp = datetime(2026, 12, 11, tzinfo=UTC)
    table = pa.Table.from_pydict(
        {"event_time": [stamp], "bid_ticks": [100], "ask_ticks": [102]}, schema=lake.SCHEMA
    )
    source = lake.Provenance("SYNTHETIC", None, "disk-pressure-test")
    monkeypatch.setattr(lake, "disk_usage", lambda _: SimpleNamespace(free=1))
    with pytest.raises(OSError) as exhausted:
        lake.write_chunk(tmp_path, table, source, min_free_bytes=2)
    assert exhausted.value.errno == ENOSPC

    def incomplete_write(data, temporary, **kwargs):
        temporary.write_bytes(b"partial synthetic batch")
        raise OSError(ENOSPC, "Injected storage pressure")

    with monkeypatch.context() as injected:
        injected.setattr(lake.pq, "write_table", incomplete_write)
        with pytest.raises(OSError) as interrupted:
            lake.write_chunk(tmp_path, table, source)
        assert interrupted.value.errno == ENOSPC
    assert not list(tmp_path.rglob("*.parquet"))
    assert not list(tmp_path.rglob("*.json"))
    assert not list(tmp_path.rglob("*.partial"))
    manifest = lake.write_chunk(tmp_path, table, source)
    assert lake.verified_file(tmp_path, manifest).is_file()

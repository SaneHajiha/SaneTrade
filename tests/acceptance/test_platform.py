from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from packages.data.lake import SCHEMA, Provenance, read_range, write_chunk
from packages.data.timebase import EventTimes, clock_skew, server_wall_to_utc
from packages.strategy_core.parameters import Parameter, Setting, StrategyVersion
from services.api.main import make_app
from services.api.settings import Settings
from tools import security, spec


def test_a47_a48():
    spec.lint()
    assert len(spec.trace()) == 37
    assert sum(task["gate"] == "G0-E" for task in spec.tasks().values()) == 21


def test_a14_secret_redaction(monkeypatch, caplog):
    marker = "SYNTHETIC_credential_value"
    monkeypatch.setenv("SANETRADE_DATABASE_URL", f"postgresql://test:{marker}@localhost/test")
    settings = Settings()
    assert marker not in repr(settings)
    assert marker not in settings.model_dump_json()
    assert marker not in caplog.text
    assert settings.connection_url() is not None
    assert security.scan_text('password = "' + "SYNTHETIC_MATCH_369205831" + '"') == [1]
    assert security.scan_text('password = "placeholder"') == []


def test_api_health_readiness_and_access():
    from unittest.mock import patch

    # Keep the no-DB contract independent from a test runner's temporary database.
    settings = Settings(database_url=None, db_password_file=None, rate_limit=3)
    with patch.object(Settings, "connection_url", return_value=None):
        with TestClient(make_app(settings)) as client:
            response = client.get("/health", headers={"X-Correlation-ID": "invalid"})
            assert response.json() == {"status": "ok"}
            assert response.headers["X-Correlation-ID"] != "invalid"
            assert client.get("/ready").json()["database"] == "unconfigured"
            assert client.get("/v1/access-status", headers={"X-Role": "owner"}).status_code == 403
            assert client.get("/health").status_code == 429
    assert "/ready" in make_app(settings).openapi()["paths"]


def test_a16_registry_and_open():
    import yaml

    definitions = yaml.safe_load(
        (spec.ROOT / "decisions/parameters.yaml").read_text(encoding="utf-8")
    )
    seeded = tuple(Parameter.model_validate(definition) for definition in definitions)
    seeded_version = StrategyVersion(id=uuid4(), parameters=seeded)
    assert seeded_version.values()["max_entry_distance"] == Decimal("0.25")
    assert seeded_version.values()["pip_size"] is None
    assert seeded_version == StrategyVersion.model_validate_json(seeded_version.model_dump_json())
    rule = dict(
        key="pip_size",
        type="decimal",
        unit="USD/pip",
        mutable=True,
        provenance="Master Plan D-016",
        scope="Fixed",
        research_only=False,
        status="OPEN",
    )
    with pytest.raises(ValidationError):
        Parameter(**{**rule, "unit": ""})
    with pytest.raises(ValidationError):
        Parameter(**rule, default=Decimal("0.1"))
    open_parameter = Parameter(**rule)
    base = StrategyVersion(id=uuid4(), active=True, parameters=(open_parameter,))
    with pytest.raises(ValidationError):
        base.active = False
    with pytest.raises(ValidationError):
        base.clone({"pip_size": Decimal("0.1")})
    proven = Parameter(
        **{**rule, "status": "ENGINEERING_DEFAULT"},
        default=Decimal("0.05"),
        min=Decimal("0.05"),
        step=Decimal("0.05"),
    )
    configured = StrategyVersion(id=uuid4(), active=True, parameters=(proven,))
    child = configured.clone({"pip_size": Decimal("0.2")})
    assert child.parent_id == configured.id and not child.active
    assert configured.diff(child)["pip_size"] == (Decimal("0.05"), Decimal("0.2"))
    assert "unit" in Parameter.model_json_schema()["required"]
    with pytest.raises(ValidationError):
        StrategyVersion(
            id=uuid4(),
            parameters=(proven,),
            settings=(Setting(key="pip_size", value=Decimal("0.21")),),
        )


def test_a22_time_subset():
    for year, march, october in [(2025, 30, 26), (2026, 29, 25)]:
        with pytest.raises(ValueError, match="DST gap"):
            server_wall_to_utc(datetime(year, 3, march, 3, 30), "Europe/Helsinki")
        autumn = datetime(year, 10, october, 3, 30)
        with pytest.raises(ValueError, match="explicit fold"):
            server_wall_to_utc(autumn, "Europe/Helsinki")
        first = server_wall_to_utc(autumn, "Europe/Helsinki", 0)
        second = server_wall_to_utc(autumn, "Europe/Helsinki", 1)
        assert second - first == timedelta(hours=1)
        assert clock_skew(second, first, timedelta(seconds=5))
        assert not clock_skew(first, first + timedelta(seconds=5), timedelta(seconds=5))
        assert EventTimes(first, first, second).received_at.tzinfo == UTC
        with pytest.raises(ValueError):
            EventTimes(second, first, first)


def test_a05_lake_subset(tmp_path):
    start = datetime(2026, 6, 7, tzinfo=UTC)
    source = Provenance("SYNTHETIC", None, "test-generator")
    table = pa.Table.from_pydict(
        dict(
            event_time=[start + timedelta(minutes=i) for i in (0, 1, 1, 2)],
            bid_ticks=[10, 11, 11, 12],
            ask_ticks=[11, 12, 12, 13],
        ),
        schema=SCHEMA,
    )
    manifest = write_chunk(tmp_path, table, source)
    assert manifest.parts[-3:-1] == ("2026", "06")
    end = start + timedelta(minutes=2)
    first = read_range(tmp_path, manifest, start, end, "duckdb")
    second = read_range(tmp_path, manifest, start, end, "polars")
    assert first.rows() == second.rows()
    assert first.height == 3
    with manifest.with_suffix(".parquet").open("ab") as stream:
        stream.write(b"altered fixture")
    with pytest.raises(ValueError, match="checksum"):
        read_range(tmp_path, manifest, start, end)


def test_a54_mock_faults():
    from mt5_bridge_ro import Fault, MockTerminal, ReadOnlyBridge

    start = datetime(2026, 6, 7, tzinfo=UTC)
    stop = start + timedelta(hours=2)
    terminals = [MockTerminal(start, 9, 60) for _ in range(2)]
    for terminal in terminals:
        terminal.now = stop
    one, two = map(ReadOnlyBridge, terminals)
    assert one.ticks("XAUUSD", start, stop) == two.ticks("XAUUSD", start, stop)
    assert len(one.rates("XAUUSD", start, stop)) == 60
    terminals[0].fault = Fault(disconnected=True)
    assert not one.heartbeat().connected
    with pytest.raises(ConnectionError):
        one.ticks("XAUUSD", start, stop)
    terminals[0].fault = Fault(
        duplicate=True, shift=timedelta(seconds=30), delay=timedelta(minutes=90)
    )
    ticks = one.ticks("XAUUSD", start, stop)
    assert len(ticks) == 62 and ticks[0] == ticks[1]
    assert ticks[0].time_label == start + timedelta(seconds=30)
    assert one.account_info()["source"] == "SYNTHETIC"
    assert one.deals(start, stop) == ()


def test_a56_ast_guard():
    assert not security.trade_hits()

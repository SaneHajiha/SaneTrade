import json
import logging

from fastapi.testclient import TestClient

from services.api.main import make_app
from services.api.settings import Settings


def test_synthetic_trace_record_uses_registered_route_and_omits_raw_query(caplog):
    with (
        caplog.at_level(logging.INFO, logger="uvicorn.error"),
        TestClient(make_app(Settings())) as client,
    ):
        response = client.get("/health?private=synthetic-fixture")
        denied = client.get("/metrics")
    assert response.status_code == 200 and denied.status_code == 403
    records = [
        json.loads(item.getMessage()) for item in caplog.records if item.name == "uvicorn.error"
    ]
    (request,) = [item for item in records if item["route"] == "/health"]
    assert request["status"] == 200
    assert request["correlation_id"] == response.headers["X-Correlation-ID"]
    assert request["trace_id"] == response.headers["X-Trace-ID"]
    assert int(request["trace_id"], 16) != 0
    assert "synthetic-fixture" not in caplog.text

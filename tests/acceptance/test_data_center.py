from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from packages.data.lake import SCHEMA, Provenance, write_chunk
from services.api.main import make_app
from services.api.settings import Settings


def test_synthetic_data_center_contract(tmp_path: Path) -> None:
    table = pa.Table.from_pydict(
        {
            "event_time": [datetime(2026, 3, 16, tzinfo=UTC)],
            "bid_ticks": [400_000],
            "ask_ticks": [400_015],
        },
        schema=SCHEMA,
    )
    manifest = write_chunk(
        tmp_path,
        table,
        Provenance(
            "SYNTHETIC",
            None,
            "SYNTHETIC-fixture",
            gaps=("synthetic hiatus",),
            quality_flags=("fixture",),
        ),
    )
    endpoint = "/v1/data/chunks?year=2026&month=3"
    with TestClient(make_app(Settings(lake_root=tmp_path))) as client:
        assert client.get(endpoint).status_code == 403
    app = make_app(Settings(lake_root=tmp_path))

    @app.middleware("http")
    async def accept_test_identity(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request.state.verified_role = "researcher"
        return await call_next(request)

    with TestClient(app) as client:
        response = client.get(endpoint)
        assert response.status_code == 200
        data = response.json()
        (chunk,) = data["chunks"]
        assert chunk["chunk_id"] == manifest.stem
        assert chunk["origin"] == "SYNTHETIC"
        assert chunk["tier"] is None
        assert chunk["gaps"] == ["synthetic hiatus"]
        assert chunk["quality_flags"] == ["fixture"]
        assert data["page_coverage"]["rows"] == 1
        assert "path" not in chunk and "bid_ticks" not in chunk

        assert client.get(endpoint + "&page=2").json()["chunks"] == []
        with manifest.with_suffix(".parquet").open("ab") as stream:
            stream.write(b"synthetic modification")
        degraded = client.get(endpoint).json()
        assert degraded["chunks"] == []
        assert degraded["rejected_chunks"] == 1

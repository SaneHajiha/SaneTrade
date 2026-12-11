from fastapi.testclient import TestClient

from services.api.main import make_app
from services.api.settings import Settings


def test_synthetic_preview_is_deterministic_and_reports_causal_event_frames():
    with TestClient(make_app(Settings())) as client:
        result = client.get("/v1/research/synthetic-preview")
        actual = result.json()
        assert result.status_code == 200 and actual == client.get(result.request.url).json()
    assert actual["provenance"] == "SYNTHETIC" and actual["splits"] == 70
    assert actual["monte_carlo_paths"] == 10_000
    assert actual["walk_forward_test_sizes"] == [16, 16, 16, 16]
    assert actual["fixed_synthetic_net_r"] != actual["atr_synthetic_net_r"]
    assert actual["frames"][0]["events"] == []
    assert actual["frames"][1]["events"][:2] == ["BOX_SUPERSEDED", "LIFT"]
    assert [frame["box_version"] for frame in actual["frames"]] == [1, 2, 2, None, None]
    assert actual["frames"][2]["events"][:2] == ["CHOCH_WARN", "MITIGATION"]
    assert actual["frames"][3]["events"][0] == "BOS_OPPOSITE"

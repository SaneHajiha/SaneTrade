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
    costs = actual["cost_sensitivity"]
    assert [row["scenario"] for row in costs] == ["low", "base", "high"]
    assert [row["basis"] for row in costs] == ["SYNTHETIC"] * 3
    amounts = [float(row["total_cost_cash"]) for row in costs]
    assert amounts[0] < amounts[1] < amounts[2]
    assert actual["frames"][0]["events"] == []
    assert actual["frames"][1]["events"][:2] == ["BOX_SUPERSEDED", "LIFT"]
    assert [frame["box_version"] for frame in actual["frames"]] == [1, 2, 2, None, None]
    assert actual["frames"][2]["events"][:2] == ["CHOCH_WARN", "MITIGATION"]
    assert actual["frames"][3]["events"][0] == "BOS_OPPOSITE"


def test_synthetic_report_formats_carry_scope_and_no_market_candidate():
    with TestClient(make_app(Settings())) as client:
        for kind in ("json", "csv", "html", "md"):
            result = client.get(f"/v1/research/synthetic-report/{kind}")
            assert result.status_code == 200 and result.headers["content-disposition"].startswith(
                "attachment"
            )
            assert "SYNTHETIC" in result.text and "NO_CANDIDATE" in result.text
        report = client.get("/v1/research/synthetic-report/json").json()
        preview = client.get("/v1/research/synthetic-preview").json()
        assert report["cost_sensitivity"] == preview["cost_sensitivity"]
        assert report["annualized_return"] is None
        assert report["cost_model"]["spread_ticks"] == 2
        assert set(report["market_tiers"].values()) == {0}

import base64
import json
from pathlib import Path
from time import time

import pytest
from fastapi.testclient import TestClient

from services.api.auth import password_verifier, recovery_hash, totp_value
from services.api.main import make_app
from services.api.settings import Settings


def test_rfc_6238_vector() -> None:
    assert totp_value(b"12345678901234567890", 59 // 30, digits=8) == "94287082"


def test_synthetic_auth_rejects_reuse_and_restricts_researcher(tmp_path: Path) -> None:
    path = tmp_path / "synthetic-auth.json"
    counter = tmp_path / "synthetic-counter.db"
    seed = bytes(range(20))
    owner_seed = bytes(range(20, 40))
    salt = bytes(16)
    sample = "synthetic user secret"
    verifier = password_verifier(sample, salt)
    path.write_text(
        json.dumps(
            {
                "identities": [
                    {
                        "login": "synthetic-owner",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": verifier,
                        "totp": base64.b32encode(owner_seed).decode(),
                    },
                    {
                        "login": "synthetic-researcher",
                        "role": "researcher",
                        "salt": salt.hex(),
                        "verifier": verifier,
                        "totp": base64.b32encode(seed).decode(),
                    },
                ]
            }
        )
    )
    path.chmod(0o600)
    config = Settings(auth_file=path, auth_counter_file=counter)
    with TestClient(make_app(config)) as client:
        malformed = client.post(
            "/v1/auth/login", json={"login": "synthetic-owner", "password": sample}
        )
        assert malformed.status_code == 422 and sample not in malformed.text
        payload = {
            "login": "synthetic-researcher",
            "password": sample,
            "code": totp_value(seed, int(time()) // 30),
        }
        login = client.post("/v1/auth/login", json=payload)
        assert login.status_code == 200 and login.json()["role"] == "researcher"
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        assert client.get("/v1/access-status", headers=headers).status_code == 403
        assert client.get("/v1/data/chunks?year=2026&month=3", headers=headers).status_code == 503
        assert client.post("/v1/auth/logout", headers=headers).status_code == 204
        assert client.get("/v1/data/chunks?year=2026&month=3", headers=headers).status_code == 403
    with TestClient(make_app(config)) as replacement:
        assert replacement.post("/v1/auth/login", json=payload).status_code == 401


def test_production_session_origin_cookie_recovery_and_revocation(tmp_path: Path) -> None:
    import secrets

    password = secrets.token_urlsafe(24)
    sample_code = secrets.token_hex(16)
    salt = secrets.token_bytes(16)
    path = tmp_path / "synthetic-production.json"
    profile = {
        "identities": [
            {
                "login": "fixture",
                "role": "owner",
                "salt": salt.hex(),
                "verifier": password_verifier(password, salt),
                "totp": base64.b32encode(secrets.token_bytes(20)).decode(),
                "recovery_hashes": [
                    recovery_hash(code, salt)
                    for code in [sample_code, *(secrets.token_hex(16) for _ in range(7))]
                ],
            }
        ]
    }
    path.write_text(json.dumps(profile), encoding="utf-8")
    path.chmod(0o600)
    origin = "https://trade.sanehajiha.ir"
    config = Settings(
        auth_file=path, auth_counter_file=tmp_path / "counters", production_sessions=True
    )
    with pytest.raises(ValueError, match="independent generated credentials"):
        with TestClient(make_app(config), base_url=origin):
            pass
    path.write_text(json.dumps(dict(profile, profile="production_generated")), encoding="utf-8")
    body = {"login": "fixture", "password": password, "code": sample_code}
    with TestClient(make_app(config), base_url=origin) as client:
        from starlette.websockets import WebSocketDisconnect

        live = "/v1/live/capture-status"
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(live, headers={"Origin": origin}),
        ):
            pytest.fail("Anonymous WebSocket accepted")
        assert client.get("/v1/auth/session").json() == {"production": True, "role": None}
        assert client.get("/v1/capture-status").status_code == 403
        assert client.get("/v1/panel-readiness").status_code == 403
        assert client.post("/v1/auth/login", json=body).status_code == 403
        allowed = {"Origin": origin}
        result = client.post("/v1/auth/login", json=body, headers=allowed)
        assert result.status_code == 200 and result.json()["access_token"] == ""
        cookie = result.headers["set-cookie"]
        assert all(
            item in cookie
            for item in ("__Host-sanetrade=", "Secure", "HttpOnly", "SameSite=strict")
        )
        assert client.get("/v1/access-status").status_code == 204
        assert client.get("/v1/auth/session").json() == {"production": True, "role": "owner"}
        assert client.get("/v1/capture-status").headers["cache-control"] == "no-store"
        ws_headers = {"Origin": origin, "Cookie": cookie.split(";", 1)[0]}
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(live, headers=dict(ws_headers, Origin="https://example.test")),
        ):
            pytest.fail("Foreign WebSocket origin accepted")
        with client.websocket_connect(live, headers=ws_headers) as socket:
            assert socket.receive_json()["status"] == "unavailable"
            socket.send_text("read-only")
            with pytest.raises(WebSocketDisconnect) as closed:
                socket.receive_json()
            assert closed.value.code == 1008
        assert (
            client.post("/v1/auth/logout", headers={"Origin": "https://example.test"}).status_code
            == 403
        )
        assert client.post("/v1/auth/logout", headers=allowed).status_code == 204
        assert client.get("/v1/access-status").status_code == 403
        assert client.get("/v1/auth/session").json()["role"] is None
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(live, headers=ws_headers):
            pytest.fail("Revoked session reused through WebSocket")
    with TestClient(make_app(config), base_url=origin) as replacement:
        assert replacement.post("/v1/auth/login", json=body, headers=allowed).status_code == 401

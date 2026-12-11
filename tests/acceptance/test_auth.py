import base64
import json
from pathlib import Path
from time import time

from fastapi.testclient import TestClient

from services.api.auth import password_verifier, totp_value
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

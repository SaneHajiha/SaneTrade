import base64
import json
import secrets
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from services.api import auth, sms_admin
from services.api.auth import password_verifier, recovery_hash, totp_value
from services.api.main import PRODUCTION_ORIGIN, make_app
from services.api.settings import Settings


def test_owner_sms_uses_encrypted_storage_and_blocks_general_delivery(tmp_path, monkeypatch):
    salt, seed = secrets.token_bytes(16), secrets.token_bytes(20)
    password, secret = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    profile = tmp_path / "synthetic-owner.json"
    recoveries = [secrets.token_hex(16) for _ in range(8)]
    profile.write_text(
        json.dumps(
            {
                "profile": "production_generated",
                "identities": [
                    {
                        "login": "fixture",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": password_verifier(password, salt),
                        "totp": base64.b32encode(seed).decode(),
                        "recovery_hashes": [recovery_hash(code, salt) for code in recoveries],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    profile.chmod(0o600)
    clock = 1_798_500_000
    monkeypatch.setattr(auth, "time", lambda: clock)
    monkeypatch.setattr(auth, "monotonic", lambda: float(clock))
    monkeypatch.setattr(sms_admin, "_now", lambda: clock)

    class ProviderFixture:
        def __init__(self, username, api_key):
            assert username == "fixture-provider"
            assert api_key.get_secret_value() == secret

        def credit(self):
            return Decimal("17.25")

        def sender_lines(self):
            return ("30009001",)

    monkeypatch.setattr(sms_admin, "MeliPayamak", ProviderFixture)
    config = Settings(
        auth_file=profile,
        auth_counter_file=tmp_path / "counter",
        production_sessions=True,
        managed_accounts=True,
        sms_external_writes_enabled=True,
    )

    def proof():
        nonlocal clock
        clock += 61
        return {"owner_password": password, "owner_code": totp_value(seed, clock // 30)}

    def api(client, path, method="GET", body=None, status=200):
        response = client.request(
            method,
            "/v1/sms" + path,
            headers={"Origin": PRODUCTION_ORIGIN},
            json=body,
        )
        assert response.status_code == status, response.text
        assert response.headers["cache-control"] == "no-store"
        assert secret not in response.text and password not in response.text
        return response.json()

    with TestClient(make_app(config), base_url=PRODUCTION_ORIGIN) as client:
        api(client, "/settings", status=403)
        assert (
            client.post(
                "/v1/auth/login",
                headers={"Origin": PRODUCTION_ORIGIN},
                json={
                    "login": "fixture",
                    "password": password,
                    "code": totp_value(seed, clock // 30),
                },
            ).status_code
            == 200
        )
        assert api(client, "/settings")["revision"] == 0
        data = {
            "revision": 0,
            "username": "fixture-provider",
            "api_key": secret,
            "sender": "30009001",
            "templates": {"sign_in": 635761, "verify_mobile": 635762, "recover_password": 635763},
            "requested": {"sign_in": True, "recover_password": True},
            "test_enabled": False,
        }
        api(
            client,
            "/settings",
            "PUT",
            {**data, "api_key": {"value": secret}, **proof()},
            status=422,
        )
        blocked = client.put("/v1/sms/settings", json={**data, **proof()})
        assert blocked.status_code == 403
        api(client, "/settings", "PUT", {**data, **proof(), "owner_password": "wrong"}, status=403)
        saved = api(client, "/settings", "PUT", {**data, **proof()})
        assert saved["revision"] == 1 and saved["key_stored"] and saved["external_writes"]
        assert saved["requested"]["sign_in"] and not api(client, "/status")["sms_mfa_enabled"]
        stored_path = tmp_path / "sms-owner-console.sqlite3"
        assert secret.encode() not in stored_path.read_bytes()
        assert (tmp_path / "sms-owner-console.key").stat().st_size == 32
        api(client, "/settings", "PUT", {**data, **proof(), "api_key": None}, status=409)
        saved = api(client, "/settings", "PUT", {**data, "revision": 1, **proof(), "api_key": None})
        assert saved["revision"] == 2 and saved["key_stored"] and "api_key" not in saved
        api(client, "/probe", "POST", status=403)
        assert api(client, "/probe", "POST", proof())["credits"] == "17.25"
        assert (
            api(
                client,
                "/test",
                "POST",
                {
                    "request_id": str(uuid4()),
                    "mobile": "۰۹۱۲۳۴۵۶۷۸۹",
                    "mode": "sender",
                    "destination_confirmed": True,
                    **proof(),
                },
                status=409,
            )["detail"]
            == "sms_otp_only"
        )
        assert api(client, "/history") == []
        assert saved["approved_templates"] == data["templates"]
        assert not any(saved["enabled_uses"].values())
        for templates in (
            {**data["templates"], "test": 635760},
            {**data["templates"], "sign_in": 635762},
        ):
            assert (
                api(
                    client,
                    "/settings",
                    "PUT",
                    {
                        **data,
                        "revision": 2,
                        "templates": templates,
                        **proof(),
                    },
                    status=409,
                )["detail"]
                == "sms_unapproved_template_or_use"
            )

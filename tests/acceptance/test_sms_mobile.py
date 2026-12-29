import base64
import json
import secrets
from pathlib import Path

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from services.api import auth, managed_auth, sms_mobile
from services.api.auth import password_verifier, totp_value
from services.api.main import PRODUCTION_ORIGIN, make_app
from services.api.settings import Settings
from services.api.sms_provider import Receipt


def test_mobile_enrollment_requires_flags_session_totp_and_a_single_use_code(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    now = [1_800_000_000]
    for module in (auth, managed_auth, sms_mobile):
        monkeypatch.setattr(module, "time", lambda: now[0])
    password, seed, salt = (
        secrets.token_urlsafe(24),
        secrets.token_bytes(20),
        secrets.token_bytes(16),
    )
    auth_file = tmp_path / "synthetic-owner.json"
    auth_file.write_text(
        json.dumps(
            {
                "identities": [
                    {
                        "login": "fixture-owner",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": password_verifier(password, salt),
                        "totp": base64.b32encode(seed).decode(),
                    }
                ]
            }
        )
    )
    auth_file.chmod(0o600)
    settings = Settings(
        auth_file=auth_file,
        auth_counter_file=tmp_path / "auth.sqlite3",
        managed_accounts=True,
        production_sessions=False,
        sms_mobile_verification_enabled=True,
        sms_external_writes_enabled=True,
    )
    app = make_app(settings)
    from services.api.sms_console import RequestedUses, StoredSettings, Templates

    fixture = StoredSettings(
        username="fake-provider",
        api_key=secrets.token_urlsafe(24),
        templates=Templates(verify_mobile=1, security_alert=2),
        requested=RequestedUses(notifications=True),
    )
    monkeypatch.setattr(sms_mobile, "_current", lambda _: (1, fixture))
    captured: list[str] = []

    class FakeProvider:
        def __init__(self, *values: object):
            pass

        def send_pattern(self, mobile: str, body_id: int, parameters: tuple[str, ...]) -> Receipt:
            assert mobile == "+989123456789" and body_id in {1, 2}
            captured.extend(parameters)
            return Receipt(1)

    monkeypatch.setattr(sms_mobile, "MeliPayamak", FakeProvider)
    with TestClient(app, base_url=PRODUCTION_ORIGIN, client=("192.0.2.1", 55000)) as client:
        accounts = app.state.accounts
        with accounts.db(write=True) as db:
            db.execute(
                "INSERT INTO member(login,name,description,role,salt,verifier,seed,last_counter) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "member-fixture",
                    "Fixture",
                    "",
                    "viewer",
                    salt,
                    password_verifier(password, salt),
                    accounts._seal("member-fixture", seed),
                    -1,
                ),
            )
        assert client.get("/v1/auth/mobile").status_code == 403
        access = client.post(
            "/v1/auth/login",
            json={
                "login": "member-fixture",
                "password": password,
                "code": totp_value(seed, now[0] // 30),
            },
        ).json()["access_token"]
        client.headers.update({"Authorization": "Bearer " + access})
        settings.sms_external_writes_enabled = False
        assert client.get("/v1/auth/mobile").status_code == 404 and not captured
        settings.sms_external_writes_enabled = True
        assert client.get("/v1/auth/mobile").json() == {"verified": False}
        now[0] += 30
        form = {
            "mobile": "09123456789",
            "password": password,
            "authenticator": totp_value(seed, now[0] // 30),
        }
        begun = client.post("/v1/auth/mobile/start", json=form)
        assert begun.status_code == 202 and len(captured) == 1
        confirm = {
            "challenge": begun.json()["challenge"],
            "mobile": form["mobile"],
            "code": captured[0],
        }
        assert client.post("/v1/auth/mobile/confirm", json=confirm).json() == {"verified": True}
        assert client.post("/v1/auth/mobile/confirm", json=confirm).status_code == 403
        assert client.get("/v1/auth/mobile").json() == {"verified": True}
        with accounts.db() as db:
            sealed = db.execute("SELECT sealed FROM member_mobile").fetchone()[0]
            assert b"09123456789" not in sealed and b"+989123456789" not in sealed
        settings.sms_security_alerts_enabled = True
        now[0] += 60
        changed = client.post(
            "/v1/auth/change-password",
            json={
                "password": password,
                "new_password": secrets.token_urlsafe(24),
                "code": totp_value(seed, now[0] // 30),
            },
        )
        assert changed.status_code == 204 and captured[-1] == "تغییر رمز عبور"
        assert client.get("/v1/auth/mobile").status_code == 403

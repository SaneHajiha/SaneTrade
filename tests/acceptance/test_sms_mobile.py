import base64
import json
import secrets
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr
from pytest import MonkeyPatch, mark

from services.api import auth, managed_auth, sms_mobile, sms_signin
from services.api.auth import password_verifier, totp_value
from services.api.main import PRODUCTION_ORIGIN, make_app
from services.api.settings import Settings
from services.api.sms_provider import Receipt, SmsError


@mark.parametrize("mode", ["general", "pilot", "pilot_provider_timeout"])
def test_mobile_enrollment_requires_flags_session_totp_and_a_single_use_code(
    tmp_path: Path, monkeypatch: MonkeyPatch, mode: str
) -> None:
    pilot = mode != "general"
    login = sms_mobile.TEST_LOGIN if pilot else "member-fixture"
    now = [1_800_000_000]
    for module in (auth, managed_auth, sms_mobile, sms_signin):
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
        api_key=SecretStr(secrets.token_urlsafe(24)),
        templates=Templates(
            verify_mobile=635762, security_alert=635764, sign_in=635761, recover_password=635763
        ),
        requested=RequestedUses(notifications=True, sign_in=True, recover_password=True),
    )
    monkeypatch.setattr(sms_mobile, "_current", lambda _: (1, fixture))
    monkeypatch.setattr(sms_signin, "_current", lambda _: (1, fixture))
    captured: list[str] = []
    templates: list[int] = []

    class FakeProvider:
        def __init__(self, *values: object):
            pass

        def send_pattern(self, mobile: str, body_id: int, parameters: tuple[str, ...]) -> Receipt:
            assert mobile == "+989123456789" and len(parameters) == 1 and parameters[0].isdigit()
            templates.append(body_id)
            captured.extend(parameters)
            if mode == "pilot_provider_timeout":
                raise SmsError("unknown")
            return Receipt(1)

    monkeypatch.setattr(sms_mobile, "MeliPayamak", FakeProvider)
    monkeypatch.setattr(sms_signin, "MeliPayamak", FakeProvider)
    with TestClient(app, base_url=PRODUCTION_ORIGIN, client=("192.0.2.1", 55000)) as client:
        accounts = app.state.accounts
        with accounts.db(write=True) as db:
            for member in {login, "other-fixture"}:
                db.execute(
                    "INSERT INTO member"
                    "(login,name,description,role,salt,verifier,seed,last_counter) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        member,
                        "Fixture",
                        "",
                        "viewer",
                        salt,
                        password_verifier(password, salt),
                        accounts._seal(member, seed),
                        -1,
                    ),
                )
        assert client.get("/v1/auth/mobile").status_code == 403
        settings.sms_mobile_single_verification_test = pilot
        if pilot:
            settings.sms_external_writes_enabled = False
            settings.sms_mobile_verification_enabled = False
            other = client.post(
                "/v1/auth/login",
                json={
                    "login": "other-fixture",
                    "password": password,
                    "code": totp_value(seed, now[0] // 30),
                },
            ).json()["access_token"]
            client.headers.update({"Authorization": "Bearer " + other})
            assert client.get("/v1/auth/mobile").status_code == 404
            assert (
                client.post(
                    "/v1/auth/mobile/start",
                    json={
                        "mobile": "09123456789",
                        "password": password,
                        "authenticator": totp_value(seed, now[0] // 30),
                    },
                ).status_code
                == 404
            )
            assert not captured
        access = client.post(
            "/v1/auth/login",
            json={
                "login": login,
                "password": password,
                "code": totp_value(seed, now[0] // 30),
            },
        ).json()["access_token"]
        client.headers.update({"Authorization": "Bearer " + access})
        if not pilot:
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
        if pilot:
            now[0] += 30
            form["authenticator"] = totp_value(seed, now[0] // 30)
            assert client.post("/v1/auth/mobile/start", json=form).status_code == 429
            assert templates == [635762] and len(captured) == 1
            assert client.get("/v1/auth/sms/options").json() == {
                "sign_in": False,
                "recover_password": False,
            }
            if mode == "pilot_provider_timeout":
                assert begun.status_code == 502
                assert client.get("/v1/auth/mobile").json() == {"verified": False}
                return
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
        if pilot:
            return
        settings.sms_security_alerts_enabled = True
        now[0] += 60
        base = "/v1/auth/sms"
        assert client.get(base + "/options").json() == {"sign_in": False, "recover_password": False}
        settings.sms_sign_in_enabled = True
        form = {"login": login, "proof": password}
        started = client.post(base + "/sign_in/start", json=form)
        assert started.status_code == 202
        finish = {**form, "challenge": started.json()["challenge"], "code": captured[-1]}
        signed = client.post(base + "/sign_in/finish", json=finish)
        assert signed.status_code == 200 and signed.json()["access_token"]
        assert client.post(base + "/sign_in/finish", json=finish).status_code == 403
        settings.sms_password_recovery_enabled = True
        now[0] += 60
        recovery = {"login": login, "proof": totp_value(seed, now[0] // 30)}
        started = client.post(base + "/recover_password/start", json=recovery)
        assert started.status_code == 202
        replacement = secrets.token_urlsafe(24)
        changed = client.post(
            base + "/recover_password/finish",
            json={
                **recovery,
                "challenge": started.json()["challenge"],
                "code": captured[-1],
                "new_password": replacement,
            },
        )
        assert changed.status_code == 204 and templates == [635762, 635761, 635763]
        assert client.get("/v1/auth/mobile").status_code == 403
        now[0] += 30
        assert (
            client.post(
                "/v1/auth/login",
                json={
                    "login": login,
                    "password": replacement,
                    "code": totp_value(seed, now[0] // 30),
                },
            ).status_code
            == 200
        )

import base64
import json
import secrets
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pytest import MonkeyPatch, mark, raises

from services.api import auth, managed_auth, mobile_bindings, sms_admin, sms_mobile, sms_signin
from services.api.auth import password_verifier, totp_value
from services.api.main import PRODUCTION_ORIGIN, make_app
from services.api.settings import Settings
from services.api.sms_provider import Receipt


@mark.parametrize("use_alias", [False, True, None], ids=["username", "mobile", "owner"])
def test_mobile_enrollment_requires_flags_session_totp_and_a_single_use_code(
    tmp_path: Path, monkeypatch: MonkeyPatch, use_alias: bool | None
) -> None:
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
        api_key=secrets.token_urlsafe(24),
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
            return Receipt(1)

    monkeypatch.setattr(sms_mobile, "MeliPayamak", FakeProvider)
    monkeypatch.setattr(sms_signin, "MeliPayamak", FakeProvider)
    with TestClient(app, base_url=PRODUCTION_ORIGIN, client=("192.0.2.1", 55000)) as client:
        accounts = app.state.accounts
        if use_alias is None:
            base = "/v1/auth/sms/sign_in"
            identity = {
                "login": "fixture-owner",
                "password": password,
                "code": totp_value(seed, now[0] // 30),
            }
            token = client.post("/v1/auth/login", json=identity).json()["access_token"]
            client.headers.update({"Authorization": "Bearer " + token})
            assert client.get("/v1/auth/mobile").status_code == 403
            settings.sms_owner_mobile_enabled = True
            assert client.get("/v1/auth/mobile").json() == {"verified": False}
            link = {
                "mobile": "09123456789",
                "password": password,
                "authenticator": identity["code"],
            }
            assert client.post("/v1/auth/mobile/start", json=link).status_code == 403
            now[0] += 30
            link["authenticator"] = totp_value(seed, now[0] // 30)
            opened = client.post("/v1/auth/mobile/start", json=link)
            assert opened.status_code == 202 and templates == [635762]
            confirm = {
                "mobile": link["mobile"],
                "code": captured[-1],
                "challenge": opened.json()["challenge"],
            }
            assert client.post("/v1/auth/mobile/confirm", json=confirm).json() == {"verified": True}
            assert client.post("/v1/auth/mobile/confirm", json=confirm).status_code == 403
            assert client.post("/v1/auth/logout").status_code == 204
            client.headers.pop("Authorization")
            settings.sms_sign_in_enabled = True
            now[0] += 120
            owner_login = {"login": "09123456789", "by_mobile": True, "proof": password}
            assert client.post(base + "/start", json=owner_login).status_code == 403
            settings.sms_owner_sign_in_enabled = True
            assert (
                client.post(
                    base + "/start", json={**owner_login, "proof": secrets.token_urlsafe(24)}
                ).status_code
                == 403
            )
            trial = client.post(base + "/start", json=owner_login)
            assert trial.status_code == 202 and templates == [635762, 635761]
            finish = {**owner_login, "code": captured[-1], "challenge": trial.json()["challenge"]}
            signed = client.post(base + "/finish", json=finish)
            assert signed.status_code == 200 and signed.json()["role"] == "owner"
            assert app.state.auth.role(signed.json()["access_token"]) == "owner"
            assert client.post(base + "/finish", json=finish).status_code == 403
            now[0] += 60
            settings.sms_password_recovery_enabled = True
            assert (
                client.post("/v1/auth/sms/recover_password/start", json=owner_login).status_code
                == 403
            )
            assert templates == [635762, 635761]
            identity["code"] = totp_value(seed, now[0] // 30)
            assert client.post("/v1/auth/login", json=identity).status_code == 200
            return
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
        with accounts.db(write=True) as db:
            mobile_bindings.reserve(accounts, db, "member-fixture", "+989123456789")
            assert not mobile_bindings.linked_logins(accounts, db, "+989123456789")
        assert (
            client.post("/v1/auth/mobile/start", json={**form, "mobile": "09123456788"}).status_code
            == 409
        )
        assert not captured
        begun = client.post("/v1/auth/mobile/start", json=form)
        history = sms_admin._required_store(settings).history(now[0])
        assert len(history) == 1 and history[0].purpose == "verify_mobile"
        assert history[0].can_check_delivery and history[0].state == "accepted"
        assert history[0].masked_mobile == "••••6789"

        assert begun.status_code == 202 and len(captured) == 1
        confirm = {
            "challenge": begun.json()["challenge"],
            "mobile": form["mobile"],
            "code": captured[0],
        }
        assert client.post("/v1/auth/mobile/confirm", json=confirm).json() == {"verified": True}
        assert client.post("/v1/auth/mobile/confirm", json=confirm).status_code == 403
        assert client.get("/v1/auth/mobile").json() == {"verified": True}
        # A concurrent confirmation must not overwrite an existing binding.
        with accounts.db(write=True) as db:
            mobile = "+989123456789"
            assert mobile_bindings.linked_logins(accounts, db, mobile) == {"member-fixture"}
            other = sms_mobile.Service(
                accounts, "another-member", "", fixture, 635762, sms_mobile.mobile_otp(accounts)
            )
            with raises(HTTPException) as conflict:
                sms_mobile._available(other, db, mobile)
            assert conflict.value.status_code == 409
            assert mobile not in str(conflict.value)
            sms_mobile._available(other, db, "+989123456788")
        with accounts.db() as db:
            sealed = db.execute("SELECT sealed FROM member_mobile").fetchone()[0]
            assert b"09123456789" not in sealed and b"+989123456789" not in sealed
        settings.sms_security_alerts_enabled = True
        now[0] += 60
        base = "/v1/auth/sms"
        assert client.get(base + "/options").json() == {"sign_in": False, "recover_password": False}
        settings.sms_sign_in_enabled = True
        identity = {"login": "member-fixture"}
        if use_alias:
            identity = {"login": "09123456789", "by_mobile": True}
            unknown = {"login": "09123456780", "by_mobile": True, "proof": password}
            assert client.post(base + "/sign_in/start", json=unknown).status_code == 403
            assert templates == [635762]
        form = {**identity, "proof": password}
        started = client.post(base + "/sign_in/start", json=form)
        assert started.status_code == 202
        finish = {**form, "challenge": started.json()["challenge"], "code": captured[-1]}
        signed = client.post(base + "/sign_in/finish", json=finish)
        assert signed.status_code == 200 and signed.json()["access_token"]
        assert client.post(base + "/sign_in/finish", json=finish).status_code == 403
        settings.sms_password_recovery_enabled = True
        now[0] += 60
        recovery = {**identity, "proof": totp_value(seed, now[0] // 30)}
        started = client.post(base + "/recover_password/start", json=recovery)
        assert started.status_code == 202
        with accounts.db() as db:
            assert not db.execute(
                "SELECT 1 FROM member_attempt WHERE login LIKE '%91234567%'"
            ).fetchone()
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
                    "login": "member-fixture",
                    "password": replacement,
                    "code": totp_value(seed, now[0] // 30),
                },
            ).status_code
            == 200
        )

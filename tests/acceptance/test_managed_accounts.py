import base64
import json
import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from services.api import auth, managed_auth
from services.api.auth import password_verifier, recovery_hash, totp_value
from services.api.main import PRODUCTION_ORIGIN, make_app
from services.api.settings import Settings


def test_managed_accounts_keep_owner_and_revoke_accounts(tmp_path: Path, monkeypatch: MonkeyPatch):
    now = [1_800_000_000]
    monkeypatch.setattr(auth, "time", lambda: now[0])
    monkeypatch.setattr(managed_auth, "time", lambda: now[0])

    owner_secret, owner_seed = secrets.token_urlsafe(24), secrets.token_bytes(20)
    salt = secrets.token_bytes(16)
    owner_file = tmp_path / "synthetic-owner.json"
    owner_file.write_text(
        json.dumps(
            {
                "profile": "production_generated",
                "identities": [
                    {
                        "login": "fixture-owner",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": password_verifier(owner_secret, salt),
                        "totp": base64.b32encode(owner_seed).decode(),
                        "recovery_hashes": [
                            recovery_hash(secrets.token_hex(16), salt) for _ in range(8)
                        ],
                    }
                ],
            }
        )
    )
    owner_file.chmod(0o600)
    original = owner_file.read_bytes()
    (tmp_path / "index.html").write_text("<html>Authenticated shell</html>", encoding="utf-8")
    settings = Settings(
        static_dir=tmp_path,
        auth_file=owner_file,
        auth_counter_file=tmp_path / "counters.sqlite3",
        production_sessions=True,
        managed_accounts=True,
        rate_limit=300,
    )
    headers = {"Origin": PRODUCTION_ORIGIN}
    owner_login = {"login": "fixture-owner", "password": owner_secret}

    def fresh() -> None:
        now[0] += 60

    def sign(client: TestClient, login: str, password: str, code: str):
        return client.post(
            "/v1/auth/login", json=dict(login=login, password=password, code=code), headers=headers
        )

    def enroll(owner: TestClient, member: TestClient, login: str, role: str):
        initial, updated = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        payload = dict(login=login, name=login, role=role, password=initial)
        if login == "first":
            payload["mobile"] = "۰۹۱۲۳۴۵۶۷۸۹"
        created = owner.post("/v1/auth/users", json=payload, headers=headers)
        assert created.status_code == 201
        key = created.json()["code"]
        form = dict(login=login, password=initial, new_password=updated, activation=key)
        assert member.post("/v1/auth/enrollment/start", json=form).status_code == 403
        enrollment = member.post("/v1/auth/enrollment/start", json=form, headers=headers)
        assert enrollment.status_code == 200 and enrollment.headers["cache-control"] == "no-store"
        data = enrollment.json()
        assert base64.b64decode(data["qr_png"]).startswith(b"\x89PNG")
        seed = base64.b32decode(parse_qs(urlparse(data["manual_setup"]).query)["secret"][0])
        proof = dict(login=login, challenge=data["challenge"], code=totp_value(seed, now[0] // 30))
        finished = member.post("/v1/auth/enrollment/confirm", json=proof, headers=headers)
        assert finished.status_code == 200 and len(finished.json()["codes"]) == 8
        assert (
            member.post("/v1/auth/enrollment/confirm", json=proof, headers=headers).status_code
            == 401
        )
        assert (
            member.post("/v1/auth/enrollment/start", json=form, headers=headers).status_code == 401
        )
        assert sign(member, login, updated, proof["code"]).status_code == 401
        return updated, seed, finished.json()["codes"]

    def member_details(owner: TestClient, login: str) -> dict:
        return next(row for row in owner.get("/v1/auth/users").json() if row["login"] == login)

    with (
        TestClient(make_app(settings), base_url=PRODUCTION_ORIGIN) as owner,
        TestClient(make_app(settings), base_url=PRODUCTION_ORIGIN) as first,
        TestClient(make_app(settings), base_url=PRODUCTION_ORIGIN) as second,
    ):
        entry = owner.get("/entry", follow_redirects=False)
        assert entry.status_code == 302 and entry.headers["location"] == "/login"
        assert entry.headers["cache-control"] == "no-store"
        assert owner.get("/panel", follow_redirects=False).headers["location"] == "/login"
        assert owner.get("/activate").headers["referrer-policy"] == "no-referrer"
        assert (
            owner.post(
                "/v1/auth/login",
                json={**owner_login, "code": totp_value(owner_seed, now[0] // 30)},
                headers=headers,
            ).status_code
            == 200
        )
        assert owner.get("/entry", follow_redirects=False).headers["location"] == "/panel"
        assert owner.get("/login", follow_redirects=False).headers["location"] == "/panel"
        assert owner.get("/panel").status_code == 200
        assert (
            owner.put(
                "/v1/auth/roles/research-read", json={"permissions": ["research"]}, headers=headers
            ).status_code
            == 204
        )
        pwd_a, seed_a, recovery_a = enroll(owner, first, "first", "viewer")
        fresh()
        pwd_b, seed_b, _ = enroll(owner, second, "second", "research-read")
        assert seed_a != seed_b
        assert member_details(owner, "first")["mobile_pending_suffix"] == "6789"
        assert not member_details(owner, "first")["mobile_verified"]
        assert "09123456789" not in owner.get("/v1/auth/users").text

        def edit_mobile(login: str, mobile: str, cancel: bool = False):
            info = member_details(owner, login)
            change = {
                key: info[key] for key in ("name", "description", "recipient_id", "role", "enabled")
            }
            return owner.put(
                "/v1/auth/users/" + login,
                json={**change, "mobile": mobile, "cancel_pending": cancel},
                headers=headers,
            )

        assert edit_mobile("second", "+989123456789").status_code == 409
        assert edit_mobile("second", "invalid").status_code == 422
        assert edit_mobile("first", "00989123456788").json()["mobile_pending_suffix"] == "6788"
        assert edit_mobile("second", "09123456789").status_code == 200
        assert edit_mobile("second", "", True).json()["mobile_pending_suffix"] is None
        assert edit_mobile("first", "").json()["mobile_pending_suffix"] == "6788"
        assert "verifier" not in member_details(owner, "first")
        assert "seed" not in member_details(owner, "first")
        fresh()
        code_a = totp_value(seed_a, now[0] // 30)
        wrong = code_a
        if wrong in {totp_value(seed_b, now[0] // 30 + offset) for offset in (-1, 0, 1)}:
            wrong = next(
                str(i).zfill(6)
                for i in range(4)
                if str(i).zfill(6) != totp_value(seed_b, now[0] // 30)
            )
        assert sign(second, "second", pwd_b, wrong).status_code == 401
        assert sign(first, "first", pwd_a, code_a).status_code == 200
        assert sign(second, "second", pwd_b, totp_value(seed_b, now[0] // 30)).status_code == 200
        first_cookie = first.cookies.get("__Host-sanetrade")
        assert first_cookie and first.get("/v1/auth/session").json()["role"] == "viewer"
        assert second.get("/entry", follow_redirects=False).headers["location"] == "/panel"
        assert second.get("/panel").status_code == 200
        assert second.get("/v1/research/synthetic-preview").status_code == 200
        for client in (first, second):
            assert client.get("/v1/auth/users").status_code == 403
            assert client.get("/v1/workspace/owner-fixtures").status_code == 403
            assert client.get("/v1/workspace/notifications").status_code == 403
        assert first.get("/v1/research/synthetic-preview").status_code == 403
        assert second.get("/v1/panel-readiness").status_code == 403

        fresh()
        assert sign(first, "first", pwd_a, recovery_a[0]).status_code == 200
        assert sign(first, "first", pwd_a, recovery_a[0]).status_code == 401
        sessions = owner.get("/v1/auth/users/first/sessions").json()
        assert len(sessions) == 2 and "token" not in sessions[0]
        changed = secrets.token_urlsafe(24)
        assert (
            first.post(
                "/v1/auth/change-password",
                json={
                    "password": pwd_a,
                    "new_password": changed,
                    "code": totp_value(seed_a, now[0] // 30),
                },
                headers=headers,
            ).status_code
            == 204
        )
        assert first.get("/v1/auth/session").json()["role"] is None
        fresh()
        assert sign(first, "first", changed, recovery_a[1]).status_code == 200
        info = member_details(owner, "first")
        edit = {key: info[key] for key in ("name", "description", "recipient_id", "role")}
        assert (
            owner.put(
                "/v1/auth/users/first", json={**edit, "enabled": False}, headers=headers
            ).status_code
            == 200
        )
        assert first.get("/v1/auth/session").json()["role"] is None
        assert (
            owner.post(
                "/v1/auth/users/second/reset",
                json={
                    "owner_password": owner_secret,
                    "owner_code": "bad",
                    "password": secrets.token_urlsafe(24),
                },
                headers=headers,
            ).status_code
            == 422
        )
        second_cookie = second.cookies.get("__Host-sanetrade")
        assert second_cookie

    with TestClient(make_app(settings), base_url=PRODUCTION_ORIGIN) as restarted:
        restarted.cookies.set("__Host-sanetrade", second_cookie, domain="trade.sanehajiha.ir")
        assert restarted.get("/v1/auth/session").json()["role"] == "research-read"
        restarted.cookies.clear()
        fresh()
        assert (
            sign(
                restarted, "fixture-owner", owner_secret, totp_value(owner_seed, now[0] // 30)
            ).status_code
            == 200
        )
        first_view = member_details(restarted, "first")
        assert not first_view["enabled"] and first_view["enrolled"]
        audit = restarted.get("/v1/auth/users/first/events").json()
        assert {event["event"] for event in audit} >= {"enrolled", "login", "password_changed"}
        fresh()
        reset = restarted.post(
            "/v1/auth/users/second/reset",
            json={
                "owner_password": owner_secret,
                "owner_code": totp_value(owner_seed, now[0] // 30),
                "password": secrets.token_urlsafe(24),
            },
            headers=headers,
        )
        assert reset.status_code == 200
        assert not member_details(restarted, "second")["enrolled"]
        assert not restarted.get("/v1/auth/users/second/sessions").json()
        assert restarted.delete("/v1/auth/users/first", headers=headers).status_code == 204
        assert member_details(restarted, "first")["deleted"]
    assert owner_file.read_bytes() == original


def test_member_session_idle_and_absolute_limit(tmp_path: Path, monkeypatch: MonkeyPatch):
    from services.api.managed_auth import Accounts, digest

    now = [1_800_000_000]
    monkeypatch.setattr(managed_auth, "time", lambda: now[0])
    accounts = Accounts(tmp_path / "counter", frozenset())
    accounts.create("sample", "Sample", "", "viewer", secrets.token_urlsafe(24), "owner")
    token = secrets.token_urlsafe(32)
    with accounts.db(write=True) as db:
        db.execute(
            "INSERT INTO member_session VALUES(?,?,?,?,?)",
            ("key", digest(token), "sample", now[0], now[0] + managed_auth.SESSION_SECONDS),
        )
    for _ in range(32):
        now[0] += 870
        assert accounts.renew_session(token) == managed_auth.SESSION_SECONDS
    now[0] += 870
    assert accounts.renew_session(token) == 90
    now[0] += 90
    assert accounts.renew_session(token) is None
    assert accounts.principal(token) is None

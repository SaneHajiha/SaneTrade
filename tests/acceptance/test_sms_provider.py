import base64
import json
import secrets
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from services.api import sms_provider
from services.api.auth import password_verifier, recovery_hash
from services.api.main import PRODUCTION_ORIGIN, make_app
from services.api.settings import Settings
from services.api.sms_provider import MeliPayamak, SmsError, ir_mobile


def test_sms_translates_iranian_numbers_and_only_uses_fixed_https(monkeypatch):
    mobile = "۰۹۱۲۳۴۵۶۷۸۹"
    assert ir_mobile(mobile) == ir_mobile("+٩٨٩١٢٣٤٥٦٧٨٩") == ir_mobile("00989123456789")
    for bad in ["9123456789", "+989123456789,09123456789", "091234 56789"]:
        with pytest.raises(ValueError, match="invalid_iranian_mobile"):
            ir_mobile(bad)
    sample = secrets.token_urlsafe(24)
    key = SecretStr(sample)
    routes = {
        "SendSMS": "852310029002",
        "BaseServiceNumber": "852310029003",
        "GetCredit": "251.25",
        "GetUserNumbers": '["30009001"]',
        "GetDeliveries2": "1",
    }

    class Transport:
        def open(self, request, timeout):
            endpoint = urlsplit(request.full_url)
            assert (endpoint.scheme, endpoint.hostname) == ("https", "rest.payamak-panel.com")
            assert not endpoint.query and sample not in request.full_url
            assert timeout == 5
            body = parse_qs(request.data.decode("ascii"))
            assert body["password"] == [sample]
            method = endpoint.path.rsplit("/", 1)[-1]
            if method == "SendSMS":
                assert body["to"] == ["09123456789"] and body["text"] == ["آزمون"]
            if method == "BaseServiceNumber":
                assert body["bodyId"] == ["37"] and body["text"] == ["مالک;۱۲۳۴۵۶"]
            return BytesIO(json.dumps({"RetStatus": 1, "Value": routes[method]}).encode())

    transport = Transport()
    monkeypatch.setattr(sms_provider, "build_opener", lambda *_: transport)
    provider = MeliPayamak("fixture", key)
    assert str(provider.credit()) == "251.25"
    assert provider.sender_lines() == ("30009001",)
    assert provider.send_text(mobile, "30009001", "آزمون").message_id == 852310029002
    assert provider.send_pattern(mobile, 37, ("مالک", "۱۲۳۴۵۶")).message_id == 852310029003
    assert provider.delivery_code(852310029002) == 1
    with pytest.raises(ValueError, match="invalid_sms_pattern_parameters"):
        provider.send_pattern(mobile, 37, ("extra;parameter",))


def test_ambiguous_dispatch_is_never_retried_or_echoed(monkeypatch):
    attempts = []
    sample = secrets.token_urlsafe(24)

    class TimeoutTransport:
        def open(self, request, timeout):
            attempts.append(request)
            raise TimeoutError(sample)

    monkeypatch.setattr(sms_provider, "build_opener", lambda *_: TimeoutTransport())
    with pytest.raises(SmsError, match="^unknown$") as caught:
        MeliPayamak("fixture", SecretStr(sample)).send_text("09123456789", "30009001", "آزمون")
    assert len(attempts) == 1 and sample not in str(caught.value)


def test_production_sms_diagnostics_require_owner_and_keep_secret_private(tmp_path: Path):
    profile, credentials = tmp_path / "synthetic-owner.json", tmp_path / "synthetic-sms.json"
    password, sample = (secrets.token_urlsafe(24) for _ in range(2))
    recovery = secrets.token_hex(16)
    salt = secrets.token_bytes(16)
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
                        "totp": base64.b32encode(secrets.token_bytes(20)).decode(),
                        "recovery_hashes": [
                            recovery_hash(code, salt)
                            for code in [recovery, *(secrets.token_hex(16) for _ in range(7))]
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    credentials.write_text(
        json.dumps(
            {
                "username": "fixture",
                "api_key": sample,
                "sender": "30009001",
                "otp_body_id": 37,
            }
        ),
        encoding="utf-8",
    )
    profile.chmod(0o600)
    credentials.chmod(0o600)
    config = Settings(
        auth_file=profile,
        auth_counter_file=tmp_path / "counter",
        production_sessions=True,
        sms_credentials_file=credentials,
    )
    headers = {"Origin": PRODUCTION_ORIGIN}
    with TestClient(make_app(config), base_url=PRODUCTION_ORIGIN) as client:
        assert client.get("/v1/sms/status").status_code == 403
        assert (
            client.post(
                "/v1/auth/login",
                headers=headers,
                json={
                    "login": "fixture",
                    "password": password,
                    "code": recovery,
                },
            ).status_code
            == 200
        )
        state = client.get("/v1/sms/status")
        assert state.status_code == 200 and state.headers["cache-control"] == "no-store"
        assert state.json() == {
            "provider": "MeliPayamak",
            "configured": True,
            "diagnostics_enabled": False,
            "sending_enabled": False,
            "sms_mfa_enabled": False,
            "sender": "30009001",
            "otp_body_id": 37,
        }
        assert sample not in state.text
        assert client.post("/v1/sms/probe").status_code == 403
        assert client.post("/v1/sms/probe", headers=headers).status_code == 409


def test_sender_discovery_accepts_the_provider_nested_envelope_only_for_that_read(monkeypatch):
    reply = {"MyBase": {"RetStatus": 1}, "Data": [{"Number": "30009001"}]}
    attempts = []

    class Transport:
        def open(self, request, timeout):
            attempts.append(urlsplit(request.full_url).path.rsplit("/", 1)[-1])
            return BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(sms_provider, "build_opener", lambda *_: Transport())
    provider = MeliPayamak("fixture", SecretStr(secrets.token_urlsafe(24)))
    assert provider.sender_lines() == ("30009001",)

    reply["Data"] = [{"Number": "unexpected"}]
    with pytest.raises(SmsError, match="^invalid_response$"):
        provider.sender_lines()

    reply["MyBase"]["RetStatus"] = 0
    with pytest.raises(SmsError, match="^rejected$"):
        provider.sender_lines()
    with pytest.raises(SmsError, match="^invalid_response$"):
        provider.credit()
    assert attempts == ["GetUserNumbers"] * 3 + ["GetCredit"]

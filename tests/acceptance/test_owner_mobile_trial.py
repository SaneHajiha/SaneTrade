import base64
import json
import secrets
from pathlib import Path
from time import time

from pydantic import SecretStr
from pytest import MonkeyPatch, mark

from infra import private_owner_mobile_verification as drill
from services.api.auth import Auth, password_verifier, totp_value
from services.api.settings import Settings
from services.api.sms_console import StoredSettings, Templates
from services.api.sms_provider import Receipt, SmsError


@mark.parametrize("provider_acknowledges", [True, False])
def test_owner_trial_constrains_delivery_and_preserves_auth(
    tmp_path: Path, monkeypatch: MonkeyPatch, provider_acknowledges: bool
) -> None:
    password, salt, seed = (
        secrets.token_urlsafe(24),
        secrets.token_bytes(16),
        secrets.token_bytes(20),
    )
    auth_file = tmp_path / "synthetic-owner.json"
    auth_file.write_text(
        json.dumps(
            {
                "profile": "production_generated",
                "identities": [
                    {
                        "login": "owner",
                        "role": "owner",
                        "salt": salt.hex(),
                        "verifier": password_verifier(password, salt),
                        "totp": base64.b32encode(seed).decode(),
                        "recovery_hashes": [secrets.token_hex(32) for _ in range(8)],
                    }
                ],
            }
        )
    )
    auth_file.chmod(0o600)
    config = Settings(
        production_sessions=True,
        auth_file=auth_file,
        auth_counter_file=tmp_path / "auth.sqlite3",
    )
    assert config.auth_counter_file is not None
    Auth(auth_file, config.auth_counter_file, production=True)
    before = auth_file.read_bytes()
    store = StoredSettings(
        username="fake-provider",
        api_key=SecretStr(secrets.token_urlsafe(24)),
        templates=Templates(verify_mobile=635762, sign_in=635761, recover_password=635763),
    )
    monkeypatch.setattr(drill, "_current", lambda _: (1, store))
    submitted: list[str] = []

    class Provider:
        def __init__(self, _user: str, _key: SecretStr) -> None:
            pass

        def send_pattern(self, mobile: str, template: int, parameters: tuple[str, ...]) -> Receipt:
            assert mobile == "+989123456789" and template == 635762
            assert len(parameters) == 1 and len(parameters[0]) == 6
            submitted.append(parameters[0])
            if not provider_acknowledges:
                raise SmsError("unknown")
            return Receipt(1)

    monkeypatch.setattr(drill, "MeliPayamak", Provider)
    totp = SecretStr(totp_value(seed, int(time()) // 30))
    mobile = SecretStr("09123456789")

    def read_code() -> str:
        assert provider_acknowledges
        return submitted[0]

    assert (
        drill.run_trial(config, SecretStr("wrong"), totp, mobile, read_code)
        == "OWNER_PASSWORD_OR_TOTP_INVALID"
    )
    assert not submitted
    status = drill.run_trial(config, SecretStr(password), totp, mobile, read_code)
    assert status == (
        "OWNER_MOBILE_CODE_VERIFIED"
        if provider_acknowledges
        else "OWNER_MOBILE_SUBMISSION_UNKNOWN_NO_RETRY"
    )
    assert drill.run_trial(config, SecretStr(password), totp, mobile, read_code) == (
        "OWNER_MOBILE_TEST_ALREADY_ATTEMPTED"
    )
    assert len(submitted) == 1 and before == auth_file.read_bytes()
    otp_file = config.auth_counter_file.with_suffix(".owner-mobile-635762.sqlite3")
    assert b"+989123456789" not in otp_file.read_bytes()

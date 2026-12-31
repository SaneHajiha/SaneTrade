"""Private, one-attempt verification of the owner's mobile using the production relay."""

import os
import re
import secrets
import sys
from collections.abc import Callable
from getpass import GetPassWarning, getpass
from pathlib import Path
from sqlite3 import Error as SqliteError
from time import time
from warnings import simplefilter

from pydantic import SecretStr, ValidationError

from services.api.auth import Auth, LoginBody
from services.api.managed_auth import private_state_key
from services.api.settings import Settings
from services.api.sms_admin import _current
from services.api.sms_challenges import OtpChallenges, OtpThrottled
from services.api.sms_console import StoredSettings, approved_template
from services.api.sms_provider import MeliPayamak, SmsError, ir_mobile

OWNER = "owner"


class TrialBlocked(Exception):
    """The trial cannot proceed; the reason contains no private inputs."""


def prerequisites(config: Settings) -> tuple[Path, Path, StoredSettings, int]:
    if not config.production_sessions or config.auth_file is None:
        raise TrialBlocked("PRODUCTION_AUTH_REQUIRED")
    counters = config.auth_counter_file
    if counters is None or not counters.is_file():
        raise TrialBlocked("PRODUCTION_AUTH_STATE_REQUIRED")
    if any(
        (
            config.sms_mobile_verification_enabled,
            config.sms_sign_in_enabled,
            config.sms_password_recovery_enabled,
            config.sms_security_alerts_enabled,
        )
    ):
        raise TrialBlocked("OTHER_SMS_AUTH_USES_MUST_BE_OFF")
    _, state = _current(config)
    template = approved_template(state.templates, "verify_mobile") if state else None
    if state is None or template is None:
        raise TrialBlocked("APPROVED_VERIFICATION_TEMPLATE_REQUIRED")
    return config.auth_file, counters, state, template


def run_trial(
    config: Settings,
    password: SecretStr,
    authenticator: SecretStr,
    mobile: SecretStr,
    read_code: Callable[[], str],
) -> str:
    auth_file, counters, state, template = prerequisites(config)
    claim = counters.with_suffix(".owner-mobile-635762.attempted")
    if claim.exists():
        return "OWNER_MOBILE_TEST_ALREADY_ATTEMPTED"
    phone = ir_mobile(mobile.get_secret_value())
    if not re.fullmatch(r"[0-9]{6}", authenticator.get_secret_value()):
        return "OWNER_AUTHENTICATOR_FORMAT_INVALID"
    auth = Auth(auth_file, counters, production=True)
    identity = auth.identities.get(OWNER)
    if identity is None or identity[0] != "owner":
        return "PRODUCTION_OWNER_REQUIRED"
    session = auth.login(LoginBody(login=OWNER, password=password, code=authenticator))
    if session is None:
        return "OWNER_PASSWORD_OR_TOTP_INVALID"
    auth.revoke(session.access_token)

    otp_file = counters.with_suffix(".owner-mobile-635762.sqlite3")
    key_file = counters.with_suffix(".owner-mobile-635762.key")
    if otp_file.exists() and not key_file.is_file():
        return "OWNER_MOBILE_TEST_STATE_UNAVAILABLE"
    try:
        # Keep the attempt across processes, even if the provider never acknowledges it.
        fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return "OWNER_MOBILE_TEST_ALREADY_ATTEMPTED"
    os.close(fd)

    otp = OtpChallenges(otp_file, private_state_key(key_file))
    otp.initialize()
    binding = secrets.token_urlsafe(24)
    context = {
        "account": OWNER,
        "mobile": phone,
        "binding": binding,
    }
    challenge = otp.reserve(
        **context, address="127.0.0.1", purpose="change_mobile", now=int(time())
    )
    try:
        MeliPayamak(state.username, state.api_key).send_pattern(phone, template, (challenge.code,))
    except SmsError as error:
        return "OWNER_MOBILE_SUBMISSION_" + error.kind.upper() + "_NO_RETRY"

    code = read_code()
    verified = otp.consume(
        challenge.challenge_id, code, **context, purpose="change_mobile", now=int(time())
    )
    return "OWNER_MOBILE_CODE_VERIFIED" if verified else "OWNER_MOBILE_CODE_NOT_VERIFIED_NO_RETRY"


def main() -> int:
    os.umask(0o077)
    try:
        config = Settings()
        prerequisites(config)
        if sys.argv[1:] == ["--preflight"]:
            print("OWNER_MOBILE_635762_PREFLIGHT_PASS")
            return 0
        if sys.argv[1:] or not sys.stdin.isatty() or not sys.stderr.isatty():
            raise TrialBlocked("PRIVATE_INTERACTIVE_TERMINAL_REQUIRED")
        simplefilter("error", GetPassWarning)
        phone = SecretStr(getpass("Your private destination mobile (hidden): ").strip())
        ir_mobile(phone.get_secret_value())
        if input("Type SEND to authorize exactly one verification SMS to that number: ") != "SEND":
            raise TrialBlocked("NOT_CONFIRMED")
        password = SecretStr(getpass("Production owner password (hidden): "))
        totp = SecretStr(getpass("Fresh Production Authenticator code (hidden): ").strip())
        status = run_trial(
            config,
            password,
            totp,
            phone,
            lambda: getpass("Enter the received verification SMS code (hidden): "),
        )
    except TrialBlocked as error:
        status = str(error)
    except (OSError, ValueError, ValidationError, GetPassWarning, SqliteError, OtpThrottled):
        status = "OWNER_MOBILE_TEST_STOPPED_CHECK_PRIVATE_STATE_BEFORE_RETRY"
    except (EOFError, KeyboardInterrupt):
        status = "OWNER_MOBILE_TEST_CANCELLED"
    print(status)
    return 0 if status == "OWNER_MOBILE_CODE_VERIFIED" else 1


if __name__ == "__main__":
    sys.exit(main())

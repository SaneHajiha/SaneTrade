import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from services.api.sms_challenges import OtpChallenges, OtpThrottled


def test_sms_otp_consumption_is_atomic_and_binding_specific(tmp_path: Path) -> None:
    store = OtpChallenges(tmp_path / "synthetic-otp.db", secrets.token_bytes(32))
    store.initialize()
    context = {
        "account": "fixture",
        "mobile": "09123456789",
        "binding": "synthetic-authentication-attempt",
        "purpose": "sign_in",
    }
    challenge = store.reserve(address="192.0.2.1", now=1000, **context)
    assert challenge.code not in repr(challenge)
    assert not store.consume(
        challenge.challenge_id,
        challenge.code,
        now=1010,
        **dict(context, binding="another-authentication-attempt"),
    )
    assert not store.consume(
        challenge.challenge_id,
        challenge.code,
        now=1010,
        **dict(context, purpose="change_mobile"),
    )
    localized = challenge.code.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(
            pool.map(
                lambda _: store.consume(
                    challenge.challenge_id,
                    localized,
                    now=1010,
                    **context,
                ),
                range(2),
            )
        )
    assert sorted(replies) == [False, True]


def test_otp_resend_expiry_attempts_and_quota(tmp_path: Path) -> None:
    store = OtpChallenges(tmp_path / "synthetic-otp.db", secrets.token_bytes(32))
    store.initialize()
    params = {
        "account": "fixture",
        "mobile": "+989123456789",
        "binding": "synthetic-authentication-attempt",
        "purpose": "sign_in",
    }
    first = store.reserve(now=1000, address="192.0.2.1", **params)
    with pytest.raises(OtpThrottled):
        store.reserve(now=1059, address="192.0.2.2", **params)
    second = store.reserve(now=1060, address="192.0.2.2", **params)
    assert not store.consume(first.challenge_id, first.code, now=1070, **params)
    wrong = "100000" if second.code != "100000" else "200000"
    for _ in range(5):
        assert not store.consume(second.challenge_id, wrong, now=1070, **params)
    assert not store.consume(second.challenge_id, second.code, now=1070, **params)
    third = store.reserve(now=1120, address="192.0.2.3", **params)
    assert not store.consume(third.challenge_id, third.code, now=third.expires_at, **params)
    with pytest.raises(OtpThrottled):
        store.reserve(now=1240, address="192.0.2.4", **params)
    with pytest.raises(OtpThrottled):
        store.reserve(now=1240, address="192.0.2.5", **dict(params, account="other"))

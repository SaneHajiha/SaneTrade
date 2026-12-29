import secrets

from services.api.managed_auth import Accounts
from services.api.notification_recipients import RecipientDraft
from services.api.notification_security import suspicious_managed_login
from services.api.recipient_dispatch import _permitted


def test_suspicious_signal_needs_recent_failures_on_same_enrolled_account(tmp_path):
    accounts = Accounts(tmp_path / "synthetic-accounts.sqlite", frozenset())
    salt = secrets.token_bytes(16)
    now = 1_798_500_000
    with accounts.db(write=True) as db:
        db.execute(
            "INSERT INTO member(login,name,description,role,salt,verifier,seed,last_counter) "
            "VALUES(?,?,?,?,?,?,?,?)",
            ("fixture", "Fixture", "", "viewer", salt, "unused", b"fixture", -1),
        )
        events = [
            ("fixture", "login_failed", now - 320),
            ("fixture", "login_failed", now - 20),
            ("fixture", "login_failed", now - 10),
            ("other", "login_failed", now - 1),
        ]
        db.executemany(
            "INSERT INTO member_audit(login,actor,event,at) VALUES(?,'fixture',?,?)", events
        )
    assert not suspicious_managed_login(accounts, "fixture", now)
    assert not suspicious_managed_login(accounts, "other", now)
    with accounts.db(write=True) as db:
        db.execute(
            "INSERT INTO member_audit(login,actor,event,at) "
            "VALUES('fixture','fixture','login_failed',?)",
            (now,),
        )
    assert suspicious_managed_login(accounts, "fixture", now)
    with accounts.db(write=True) as db:
        db.execute(
            "INSERT INTO member_audit(login,actor,event,at) VALUES('fixture','fixture','login',?)",
            (now,),
        )
    assert not suspicious_managed_login(accounts, "fixture", now)


def test_recipient_permissions_and_channels_route_topics_only():
    profile = RecipientDraft(
        name="Fixture",
        topics={"technical", "daily_report", "ai_analysis"},
        topic_channels={"technical": "bale", "daily_report": "telegram", "ai_analysis": "bale"},
    )
    assert _permitted(profile, "CAPTURE_STALE", "bale")
    assert not _permitted(profile, "CAPTURE_STALE", "telegram")
    assert _permitted(profile, "DAILY_HEALTH", "telegram")
    assert not _permitted(profile, "DAILY_HEALTH", "bale")
    assert not _permitted(profile, "SECURITY_LOGIN_ANOMALY", "bale")
    assert not _permitted(
        profile.model_copy(update={"access": "technical_only"}), "AI_ANALYSIS", "bale"
    )

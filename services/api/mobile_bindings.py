"""Pending invitations reserve numbers but cannot authenticate anyone."""

import secrets
import sqlite3
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from fastapi import HTTPException

if TYPE_CHECKING:
    from services.api.managed_auth import Accounts


def linked_logins(accounts: "Accounts", db: sqlite3.Connection, mobile: str) -> set[str]:
    """Resolve existing encrypted bindings without a plaintext or guessable phone index."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='member_mobile'"
    ).fetchone():
        return set()
    matches = set()
    for login, sealed in db.execute(
        "SELECT login,sealed FROM member_mobile JOIN member USING(login) WHERE NOT deleted"
    ):
        try:
            number = accounts.cipher.decrypt(
                sealed[:12], sealed[12:], f"sanetrade.sms.mobile:{login}".encode()
            )
        except (InvalidTag, ValueError):
            raise HTTPException(503, "mobile_otp_key_unavailable") from None
        if secrets.compare_digest(number, mobile.encode()):
            matches.add(str(login))
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_mobile'"
    ).fetchone():
        for login, sealed in db.execute("SELECT login,sealed FROM owner_mobile"):
            if secrets.compare_digest(owner_number(accounts, login, sealed), mobile):
                matches.add(login)
    return matches


def owner_number(accounts: "Accounts", login: str, sealed: bytes) -> str:
    try:
        return accounts.cipher.decrypt(
            sealed[:12], sealed[12:], f"sanetrade.sms.owner:{login}".encode()
        ).decode("ascii")
    except (InvalidTag, ValueError):
        raise HTTPException(503, "mobile_otp_key_unavailable") from None


def pending(accounts: "Accounts", db: sqlite3.Connection, login: str) -> str | None:
    row = db.execute("SELECT sealed FROM member_mobile_pending WHERE login=?", (login,)).fetchone()
    if not row:
        return None
    sealed = row[0]
    try:
        return accounts.cipher.decrypt(
            sealed[:12], sealed[12:], f"sanetrade.sms.pending:{login}".encode()
        ).decode("ascii")
    except (InvalidTag, ValueError):
        raise HTTPException(503, "mobile_otp_key_unavailable") from None


def check_number(
    accounts: "Accounts", db: sqlite3.Connection, login: str, mobile: str, *, confirming: bool
) -> None:
    if linked_logins(accounts, db, mobile) - {login}:
        raise HTTPException(409, "mobile_unavailable")
    for row in db.execute(
        "SELECT login FROM member_mobile_pending JOIN member USING(login) WHERE NOT deleted"
    ):
        user = row[0]
        number = pending(accounts, db, user)
        if not number:
            raise HTTPException(503, "mobile_otp_key_unavailable")
        same = secrets.compare_digest(number, mobile)
        if (same and login != user) or (confirming and login == user and not same):
            raise HTTPException(409, "mobile_unavailable")


def reserve(accounts: "Accounts", db: sqlite3.Connection, login: str, mobile: str | None) -> None:
    if not mobile:
        return
    check_number(accounts, db, login, mobile, confirming=False)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='member_mobile_delivery'").fetchone():
        db.execute("DELETE FROM member_mobile_delivery WHERE login=?", (login,))
    if login in linked_logins(accounts, db, mobile):
        db.execute("DELETE FROM member_mobile_pending WHERE login=?", (login,))
        return
    nonce = secrets.token_bytes(12)
    sealed = nonce + accounts.cipher.encrypt(
        nonce, mobile.encode("ascii"), f"sanetrade.sms.pending:{login}".encode()
    )
    db.execute(
        "INSERT OR REPLACE INTO member_mobile_pending(login,sealed) VALUES(?,?)", (login, sealed)
    )

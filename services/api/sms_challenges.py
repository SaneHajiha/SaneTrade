"""Private persistent OTP primitives. This module cannot issue an authenticated session."""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path
from typing import Literal

from services.api.sms_provider import ir_mobile

type Purpose = Literal["sign_in", "enroll", "change_mobile", "recover_password"]
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


@dataclass(frozen=True)
class OtpPolicy:
    validity: int = 120
    resend_delay: int = 60
    attempts: int = 5
    account_limit: int = 3
    address_limit: int = 12
    mobile_limit: int = 3
    service_limit: int = 80
    quota_window: int = 900

    def __post_init__(self) -> None:
        if not (
            1 <= self.resend_delay < self.validity <= self.quota_window <= 3600
            and 1 <= self.attempts <= 5
            and 1 <= self.account_limit <= self.service_limit <= 1000
            and 1 <= self.address_limit <= self.service_limit
            and 1 <= self.mobile_limit <= self.service_limit
        ):
            raise ValueError("invalid_otp_policy")


class OtpThrottled(Exception):
    """Reservation was denied before generating a sendable challenge."""


@dataclass(frozen=True)
class IssuedOtp:
    challenge_id: str
    code: str = field(repr=False)
    expires_at: int


class OtpChallenges:
    def __init__(self, path: Path, signing_key: bytes, policy: OtpPolicy = OtpPolicy()) -> None:
        if len(signing_key) < 32:
            raise ValueError("independent_otp_key_required")
        self._key = signing_key
        self._file = path
        self._policy = policy

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self._file, timeout=3)

    def initialize(self) -> None:
        """Create tables in the private auth store; deployment controls its permissions."""
        with closing(self._open()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sms_otp_challenge (
                  id TEXT PRIMARY KEY, account TEXT NOT NULL, mobile TEXT NOT NULL,
                  address TEXT NOT NULL, binding TEXT NOT NULL, purpose TEXT NOT NULL,
                  verifier TEXT NOT NULL, issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                  attempts INTEGER NOT NULL DEFAULT 0, consumed INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS sms_otp_issued ON sms_otp_challenge(issued_at);
            """)

    def _digest(self, *values: str) -> str:
        encoded = json.dumps(values, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        return hmac.new(self._key, encoded, hashlib.sha256).hexdigest()

    def _identity(self, account: str, mobile: str, binding: str) -> tuple[str, str, str]:
        if not account or len(account) > 160 or not 16 <= len(binding) <= 180:
            raise ValueError("invalid_otp_binding")
        return (
            self._digest("account", account),
            self._digest("mobile", ir_mobile(mobile)),
            self._digest("binding", binding),
        )

    def reserve(
        self,
        *,
        account: str,
        mobile: str,
        address: str,
        binding: str,
        purpose: Purpose,
        now: int,
    ) -> IssuedOtp:
        subject, phone, ticket = self._identity(account, mobile, binding)
        sender = self._digest("address", str(ip_address(address)))
        policy = self._policy
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            since = now - policy.quota_window
            db.execute("DELETE FROM sms_otp_challenge WHERE issued_at <= ?", (since,))
            counts = db.execute(
                """
                SELECT count(*), coalesce(sum(account = ?), 0), coalesce(sum(mobile = ?), 0),
                    coalesce(sum(address = ?), 0),
                    max(CASE WHEN account = ? THEN issued_at END)
                FROM sms_otp_challenge WHERE issued_at > ?
            """,
                (subject, phone, sender, subject, since),
            ).fetchone()
            total, account_total, phone_total, address_total, latest = counts
            if (
                total >= policy.service_limit
                or account_total >= policy.account_limit
                or phone_total >= policy.mobile_limit
                or address_total >= policy.address_limit
                or latest is not None
                and latest > now - policy.resend_delay
            ):
                raise OtpThrottled("sms_challenge_rate_limited")
            challenge_id, code = secrets.token_urlsafe(24), f"{secrets.randbelow(10**6):06d}"
            verifier = self._digest("otp", challenge_id, subject, phone, ticket, purpose, code)
            db.execute(
                """
                UPDATE sms_otp_challenge SET consumed=1, verifier=''
                WHERE account=? AND purpose=? AND consumed=0
            """,
                (subject, purpose),
            )
            expires_at = now + policy.validity
            db.execute(
                """
                INSERT INTO sms_otp_challenge
                  (id,account,mobile,address,binding,purpose,verifier,issued_at,expires_at)
                  VALUES (?,?,?,?,?,?,?,?,?)
            """,
                (challenge_id, subject, phone, sender, ticket, purpose, verifier, now, expires_at),
            )
        return IssuedOtp(challenge_id, code, expires_at)

    def consume(
        self,
        challenge_id: str,
        code: str,
        *,
        account: str,
        mobile: str,
        binding: str,
        purpose: Purpose,
        now: int,
    ) -> bool:
        number = code.strip().translate(_DIGITS)
        if not re.fullmatch(r"[A-Za-z0-9_-]{32}", challenge_id) or not re.fullmatch(
            r"[0-9]{6}", number
        ):
            return False
        subject, phone, ticket = self._identity(account, mobile, binding)
        verifier = self._digest("otp", challenge_id, subject, phone, ticket, purpose, number)
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """
                SELECT verifier,attempts FROM sms_otp_challenge
                WHERE id=? AND account=? AND mobile=? AND binding=? AND purpose=?
                  AND consumed=0 AND expires_at>? AND attempts<?
            """,
                (challenge_id, subject, phone, ticket, purpose, now, self._policy.attempts),
            ).fetchone()
            if row is None:
                return False
            accepted = hmac.compare_digest(str(row[0]), verifier)
            exhausted = row[1] + 1 >= self._policy.attempts
            terminal = accepted or exhausted
            db.execute(
                """
                UPDATE sms_otp_challenge SET attempts=attempts+1, consumed=?, verifier=? WHERE id=?
            """,
                (int(terminal), "" if terminal else row[0], challenge_id),
            )
            return accepted

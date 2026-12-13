"""Short-lived, one-use acknowledgment of a synthetic signal. No execution bridge."""

import hashlib
import hmac
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path


class ResearchApprovals:
    def __init__(self, path: Path, master_key: bytes) -> None:
        self.path = path
        self._key = hmac.digest(master_key, b"sanetrade/research-approval/v1", "sha256")
        with closing(sqlite3.connect(path, timeout=4)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS research_approval(
                    token_digest TEXT PRIMARY KEY, actor TEXT NOT NULL, signal_digest TEXT NOT NULL,
                    reference INTEGER NOT NULL, max_deviation INTEGER NOT NULL,
                    expires INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0
                )
            """)

    def issue(
        self,
        actor: str,
        signal_digest: str,
        reference: int,
        max_deviation: int,
        expires: int,
        now: int,
    ) -> str:
        if not (
            re.fullmatch(r"[a-f0-9]{64}", signal_digest)
            and 0 < reference <= 10**9
            and 0 <= max_deviation <= 10**6
            and now < expires <= now + 300
        ):
            raise ValueError("Invalid synthetic approval bounds")
        identifier = secrets.token_hex(24)
        seal = hmac.digest(self._key, identifier.encode(), "sha256").hex()
        token = f"{identifier}.{seal}"
        digest = hashlib.sha256(token.encode()).hexdigest()
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.execute("DELETE FROM research_approval WHERE expires<=?", (now,))
            db.execute(
                "INSERT INTO research_approval VALUES(?,?,?,?,?,?,0)",
                (digest, actor, signal_digest, reference, max_deviation, expires),
            )
        return token

    def consume(
        self, token: str, actor: str, signal_digest: str, observed_ticks: int, now: int
    ) -> bool:
        if (
            not re.fullmatch(r"[a-f0-9]{48}\.[a-f0-9]{64}", token)
            or not 0 < observed_ticks <= 10**9
        ):
            return False
        identifier, seal = token.split(".", 1)
        if not hmac.compare_digest(
            seal, hmac.digest(self._key, identifier.encode(), "sha256").hex()
        ):
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            row = db.execute(
                """
                UPDATE research_approval SET used=1 WHERE token_digest=? AND actor=?
                AND signal_digest=? AND NOT used AND expires>?
                AND abs(reference-?)<=max_deviation
                """,
                (digest, actor, signal_digest, now, observed_ticks),
            )
            return row.rowcount == 1

from datetime import UTC, datetime, timedelta

from packages.strategy_core.risk import stop_reentry


def test_stop_blocks_reentry_until_explicit_cooldown_and_fresh_manual_review():
    stop = datetime(2026, 3, 16, tzinfo=UTC)
    delay = timedelta(minutes=10)
    after = stop + delay
    data = dict(ledger_current=True, last_stop_at=stop, minimum_cooldown=delay)
    assert stop_reentry(now=stop, manual_review_at=None, **data) == "COOLDOWN"
    assert stop_reentry(now=after, manual_review_at=stop, **data) == "MANUAL_REVIEW_REQUIRED"
    assert stop_reentry(now=after, manual_review_at=after, **data) == "RESEARCH_REVIEWED"
    data.update(ledger_current=False)
    assert stop_reentry(now=after, manual_review_at=after, **data) == "UNKNOWN_STOP_HISTORY"

"""CX-033 synthetic planted divergences; real A20 acceptance remains separate."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from packages.data.feed_divergence import FeedClose, compare_h4_closes
from packages.data.timebase import EventTimes

START = datetime(2026, 11, 12, 4, tzinfo=UTC)


def close(index: int, value: str, delay: int = 0) -> FeedClose:
    stamp = START + timedelta(hours=4 * index)
    available = stamp + timedelta(seconds=delay)
    return FeedClose(EventTimes(stamp, available, available), Decimal(value))


def test_exact_matching_flags_planted_differences_and_reports_coverage():
    broker = [close(0, "3400"), close(1, "3401"), close(2, "3402")]
    research = [close(0, "3400.25"), close(1, "3400.50", 15), close(3, "3403")]
    report = compare_h4_closes(
        broker, research, as_of=START + timedelta(days=1), threshold=Decimal(".25")
    )
    assert [row.difference for row in report.matches] == [Decimal(".25"), Decimal("-.5")]
    assert [row.alert for row in report.matches] == [False, True]
    assert report.matches[1].available_at == research[1].times.available_at
    assert report.missing_broker == (research[2].times.event_time,)
    assert report.missing_research == (broker[2].times.event_time,)


def test_late_samples_cannot_change_report_and_duplicate_labels_fail_closed():
    initial = close(0, "3400")
    next_close = close(1, "3402", 3)
    cutoff = next_close.times.event_time
    early = compare_h4_closes([initial], [initial], as_of=cutoff, threshold=Decimal(0))
    assert (
        compare_h4_closes([initial, next_close], [initial], as_of=cutoff, threshold=Decimal(0))
        == early
    )
    with pytest.raises(ValueError, match="Duplicate"):
        compare_h4_closes([initial, initial], [], as_of=cutoff, threshold=Decimal(0))

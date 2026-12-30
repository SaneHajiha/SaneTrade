from datetime import UTC, datetime, timedelta

import pytest

from packages.data.bars import ClockSegment, QuoteTick, build_bars

BASE = datetime(2026, 3, 16, tzinfo=UTC)


def test_synthetic_sparse_offset_bars_preserve_equal_stamp_ticks() -> None:
    cutoff = BASE + timedelta(days=4)
    clock = (ClockSegment(BASE, cutoff, 7200),)
    ticks = (
        QuoteTick(BASE + timedelta(minutes=51), 2, 110, 113),
        QuoteTick(BASE + timedelta(minutes=51), 1, 100, 103),
        QuoteTick(BASE + timedelta(days=3), 3, 90, 91),
    )
    one = build_bars(ticks, frame="M1", clock=clock, available_through=cutoff)
    four = build_bars(ticks, frame="H4", clock=clock, available_through=cutoff)
    assert len(one) == len(four) == 2  # synthetic closure is not forward-filled
    assert four[0].volume == one[0].volume == 2
    assert (four[0].open_ticks, four[0].close_ticks) == (100, 110)
    assert four[0].close_spread_ticks == 3
    assert four[-1].opens_utc == BASE + timedelta(days=2, hours=22)
    assert four == build_bars(reversed(ticks), frame="H4", clock=clock, available_through=cutoff)


def test_synthetic_clock_change_splits_repeated_wall_time() -> None:
    transition = BASE + timedelta(hours=2)
    cutoff = BASE + timedelta(hours=6)
    clock = (ClockSegment(BASE, transition, 10800), ClockSegment(transition, cutoff, 7200))
    ticks = (
        QuoteTick(transition - timedelta(minutes=1), 1, 100, 103),
        QuoteTick(transition, 2, 110, 113),
    )
    bars = build_bars(ticks, frame="H4", clock=clock, available_through=cutoff)
    assert len(bars) == 2
    assert bars[0].closes_utc == bars[1].opens_utc == transition
    assert [bar.original_offset_seconds for bar in bars] == [10800, 7200]
    assert build_bars(ticks, frame="H4", clock=clock, available_through=transition) == bars[:1]
    with pytest.raises(ValueError, match="covers"):
        build_bars(
            (QuoteTick(BASE - timedelta(seconds=1), 1, 100, 101),),
            frame="H4",
            clock=clock,
            available_through=cutoff,
        )


def test_native_bid_volume_keeps_ask_only_quotes_and_millisecond_order() -> None:
    cutoff = BASE + timedelta(minutes=1)
    clock = (ClockSegment(BASE, cutoff, 0),)
    ticks = (
        QuoteTick(BASE, 0, 100, 103, 2 | 4),
        QuoteTick(BASE + timedelta(milliseconds=2), 1, 100, 104, 4),
        QuoteTick(BASE + timedelta(milliseconds=2), 2, 101, 104, 2),
        QuoteTick(BASE + timedelta(milliseconds=2), 3, 101, 106, 4),
    )
    (bar,) = build_bars(reversed(ticks), frame="M1", clock=clock, available_through=cutoff)
    assert (bar.open_ticks, bar.high_ticks, bar.low_ticks, bar.close_ticks) == (100, 101, 100, 101)
    assert (bar.volume, bar.close_spread_ticks) == (2, 5)


def test_native_minute_rollups_match_every_supported_higher_frame():
    opens = BASE + timedelta(hours=2)
    through = opens + timedelta(hours=4)
    clock = (ClockSegment(opens, through, 7200),)
    quotes = tuple(
        QuoteTick(opens + timedelta(minutes=i), i, 100 + (i % 7), 110 + (i % 7), 2)
        for i in range(240)
        if i not in (0, 60, 120)
    )
    minutes = build_bars(quotes, frame="M1", clock=clock, available_through=through)
    for frame in ("M15", "H1", "H4"):
        higher = build_bars(quotes, frame=frame, clock=clock, available_through=through)
        assert higher == build_bars(
            reversed(quotes), frame=frame, clock=clock, available_through=through
        )
        for bar in higher:
            group = [m for m in minutes if bar.opens_utc <= m.opens_utc < bar.closes_utc]
            assert (bar.open_ticks, bar.high_ticks, bar.low_ticks, bar.close_ticks, bar.volume) == (
                group[0].open_ticks,
                max(m.high_ticks for m in group),
                min(m.low_ticks for m in group),
                group[-1].close_ticks,
                sum(m.volume for m in group),
            )

from random import Random

from mt5_bridge_ro.raw_capture import Window, next_window

from packages.data.multiplicity import ObservedTick, merge_overlapping_batches


def test_synthetic_overlap_keeps_equal_timestamp_multiplicity() -> None:
    tick = ObservedTick(1000, b"a")
    diverse = ObservedTick(1000, b"b")
    older = ObservedTick(999, b"z")
    assert merge_overlapping_batches(
        ((tick, tick, diverse), (older, diverse, tick), (tick, tick, tick))
    ) == (older, tick, tick, tick, diverse)


def test_synthetic_day_with_disconnect_and_backfill() -> None:
    random = Random(247)  # noqa: S311 — reproducible synthetic outages
    day_seconds = 24 * 60 * 60
    expected = []
    for second in range(1, day_seconds, 11):
        primary = ObservedTick(second * 1000, b"a")
        expected.extend((primary, primary, ObservedTick(second * 1000, b"b")))
    batches = []
    cursor = 0
    missed_windows: list[Window] = []
    tick_by_second = {
        tick.source_time_ms // 1000: tuple(expected[index : index + 3])
        for index, tick in enumerate(expected)
        if index % 3 == 0
    }
    for latest in range(15, day_seconds + 140, 15):
        window = next_window(cursor, latest, overlap=10, limit=120)
        if random.randrange(6) == 0 and latest < day_seconds:
            missed_windows.append(window)
            continue
        batches.append(
            tuple(
                tick
                for second in range(window.start, window.stop + 1)
                for tick in tick_by_second.get(second, ())
            )
        )
        cursor = window.stop
    assert missed_windows
    assert cursor >= day_seconds - 1
    assert merge_overlapping_batches(batches) == tuple(expected)

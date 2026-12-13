import pytest

from packages.data.quality import ObservedGap, Quarantined, QuoteSample, assess_quotes


def test_synthetic_quality_preserves_row_identity_and_equal_timestamps() -> None:
    samples = (
        QuoteSample(0, 100, 102),
        QuoteSample(0, 100, 102),
        QuoteSample(1, 104, 103),
        QuoteSample(2, 140, 142),
        QuoteSample(3, 104, 106),
        QuoteSample(2, 104, 106),
        QuoteSample(19, 140, 142),
    )
    report = assess_quotes(samples, max_gap_ms=10, max_midpoint_move_ticks=5)
    assert report.total_rows == 7
    assert report.quarantine == (
        Quarantined(2, samples[2], ("CROSSED_QUOTE",)),
        Quarantined(3, samples[3], ("MIDPOINT_JUMP",)),
        Quarantined(5, samples[5], ("TIME_REGRESSION",)),
    )
    assert report.open_intervals == (ObservedGap(3, 19),)


def test_synthetic_nonpositive_and_explicit_parameters() -> None:
    sample = QuoteSample(1, 0, 1)
    report = assess_quotes((sample,), max_gap_ms=1, max_midpoint_move_ticks=1)
    assert report.quarantine == (Quarantined(0, sample, ("NONPOSITIVE_QUOTE",)),)
    with pytest.raises(ValueError, match="thresholds"):
        assess_quotes((), max_gap_ms=0, max_midpoint_move_ticks=1)

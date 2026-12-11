from datetime import UTC, datetime

from hypothesis import given
from hypothesis import strategies as st

from packages.data.timebase import utc


@given(
    st.datetimes(
        min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1), timezones=st.timezones()
    )
)
def test_utc_normalization_preserves_instant(value):
    normalized = utc(value)
    assert normalized.timestamp() == value.timestamp()
    assert normalized.tzinfo == UTC
    assert utc(normalized) == normalized

from hypothesis import given, settings
from hypothesis import strategies as st

from tools.differential_structure import compare


def test_independent_reducer_covers_every_event_kind():
    result = compare()
    assert result["missing"] == []
    assert result["bars"] == 5040


@given(st.integers(min_value=0, max_value=2**32 - 1))
@settings(max_examples=30, deadline=None)
def test_independent_generated_policy_tapes(seed):
    assert compare(seed=seed, tapes=4, bars=36)["bars"] == 144

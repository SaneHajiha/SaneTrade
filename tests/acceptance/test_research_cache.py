from pathlib import Path

import pytest

from packages.strategy_core.research_cache import ResearchCache, outcome_key, structure_key


def test_synthetic_cache_partition_and_restart_identity(tmp_path: Path) -> None:
    path = tmp_path / "synthetic-cache.sqlite3"
    train = structure_key(source="a" * 64, policy="b" * 64, version="c" * 64, stage="train")
    oos = structure_key(source="a" * 64, policy="b" * 64, version="c" * 64, stage="oos")
    params = {"signal": "d" * 64, "exits": "e" * 64, "costs": "f" * 64, "resolver": "0" * 64}
    out = outcome_key(structure=train, **params)
    cache = ResearchCache(path)
    assert cache.get_or_compute(train, lambda: b"synthetic bars") == b"synthetic bars"
    assert cache.get_or_compute(out, lambda: b"synthetic outcome") == b"synthetic outcome"
    assert cache.usage("structure").misses == 1
    cache.close()
    resumed = ResearchCache(path)
    assert resumed.get_or_compute(out, lambda: b"not used") == b"synthetic outcome"
    assert resumed.usage("outcome").hit_rate == 1
    assert resumed.get_or_compute(oos, lambda: b"synthetic OOS bars") == b"synthetic OOS bars"
    resumed.conn.execute("UPDATE research_cache SET value=? WHERE key=?", (b"tamper", out.digest))
    with pytest.raises(ValueError, match="checksum"):
        resumed.get_or_compute(out, lambda: b"not used")
    resumed.close()

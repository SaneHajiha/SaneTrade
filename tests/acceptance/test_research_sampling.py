from datetime import UTC, datetime, timedelta
from random import Random

from packages.strategy_core.research_sampling import (
    Label,
    MonteCarloPolicy,
    anchored_walk_forward,
    combinatorial_purged,
    simulate,
)


def test_synthetic_folds_purge_overlapping_labels() -> None:
    start = datetime(2026, 3, 16, tzinfo=UTC)
    labels = tuple(
        Label(start + timedelta(days=index), start + timedelta(days=index + 2))
        for index in range(15)
    )
    one_day = timedelta(days=1)
    walk = anchored_walk_forward(labels, minimum_train=5, test_size=3, purge=one_day)
    assert walk[0].train == (0, 1)
    cpcv = combinatorial_purged(labels, groups=5, test_groups=2, embargo=one_day)
    assert len(cpcv) == 10 and any(fold.purged for fold in cpcv)
    for fold in (*walk, *cpcv):
        assert not set(fold.train).intersection(fold.test)
        for i in fold.train:
            for j in fold.test:
                assert labels[i].exit < labels[j].entry or labels[j].exit < labels[i].entry


def test_synthetic_ten_thousand_paths_match_parallel_execution() -> None:
    config = MonteCarloPolicy(10_000, 6, 2, 247, 0.025, 0.03, 0.10, 0.05, 0.1)
    observed = (0.25, -0.5, 0.5, -0.13, 0.08)
    serial = simulate(observed, config, workers=1)
    parallel = simulate(observed, config, workers=2)
    assert serial == parallel
    assert serial.paths == 10_000
    assert serial.expected_r_interval_95[1] > serial.expected_r_interval_95[0]
    assert serial.drawdown_r_95th >= 0


def test_ten_thousand_randomized_folds_respect_exit_time() -> None:
    start = datetime(2026, 3, 16, tzinfo=UTC)
    random = Random(460)  # noqa: S311 - reproducible synthetic inputs
    examined = 0
    for _ in range(2_000):
        holding_days = [random.randrange(8) for _ in range(random.randint(12, 28))]
        labels = tuple(
            Label(start + timedelta(days=index), start + timedelta(days=index + duration))
            for index, duration in enumerate(holding_days)
        )
        gap = timedelta(days=random.randrange(3))
        walk = anchored_walk_forward(labels, minimum_train=8, test_size=3, purge=gap)
        cpcv = combinatorial_purged(labels, groups=4, test_groups=2, embargo=gap)
        for fold in (*walk, *cpcv):
            for i in fold.train:
                for j in fold.test:
                    assert labels[i].exit < labels[j].entry or labels[j].exit < labels[i].entry
            if fold.train and fold.test:
                examined += 1
        for fold in walk:
            assert max(labels[i].exit for i in fold.train) < labels[fold.test[0]].entry - gap
    assert examined >= 10_000

from packages.strategy_core.null_benchmark import fair_walk_control


def test_synthetic_fair_walk_negative_control_is_seeded_and_counts_all_paths() -> None:
    settings = dict(
        seed=247,
        experiments=250,
        paths_per_experiment=32,
        horizon_steps=400,
        stop_ticks=1,
        target_ticks=2,
        alpha=0.05,
        confidence=0.95,
    )
    control = fair_walk_control(**settings)
    assert control == fair_walk_control(**settings)
    assert control.provenance == "SYNTHETIC" and control.reason is None
    assert control.targets + control.stops == 8000 and control.censored == 0
    assert abs(control.targets / 8000 - control.expected_target_probability) < 0.02
    assert control.rejection_interval is not None and control.rejection_rate is not None
    lower, upper = control.rejection_interval
    assert lower < control.rejection_rate < upper < 0.10


def test_censored_negative_control_does_not_claim_a_false_positive_rate() -> None:
    control = fair_walk_control(
        seed=55,
        experiments=8,
        paths_per_experiment=16,
        horizon_steps=1,
        stop_ticks=2,
        target_ticks=3,
        alpha=0.05,
        confidence=0.95,
    )
    assert control.targets == control.stops == 0 and control.censored == 128
    assert control.rejection_rate is control.rejection_interval is None
    assert control.reason == "CENSORED_PATHS"

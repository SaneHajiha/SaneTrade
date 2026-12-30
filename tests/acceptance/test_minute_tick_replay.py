import hashlib
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random

import pytest

from packages.strategy_core.backtest import MinuteQuote
from packages.strategy_core.costs import ObservedQuote
from packages.strategy_core.minute_tick_replay import TickMinute, resolve_m1_tick
from packages.strategy_core.research_cache import ResearchCache, outcome_key, structure_key
from packages.strategy_core.signals import ExitPlan, Signal
from packages.strategy_core.structure import wire

START = datetime(2026, 3, 5, tzinfo=UTC)
END = START + timedelta(minutes=1)
MID = START + timedelta(seconds=30)
PLAN = ExitPlan(
    Signal("synthetic", START, "LONG", 1, "trend", Decimal(100), Decimal(120)),
    "FIXED",
    Decimal(100),
    Decimal(80),
    Decimal(120),
)
BAR = MinuteQuote(START, END, 100, 121, 79, 1)


def test_falls_back_to_stop_first_and_respects_t0_publication_cutoff() -> None:
    published = END + timedelta(seconds=1)
    window = TickMinute(
        START,
        published,
        (
            ObservedQuote(START, 100, 101),
            ObservedQuote(MID, 121, 122),
            ObservedQuote(MID, 79, 80),
        ),
    )
    early = resolve_m1_tick(PLAN, (BAR,), (window,), entry_at=START, as_of=END)
    assert (early.reason, early.source, early.exit_side_ticks) == ("STOP", "SL_FIRST", 80)
    assert early.execution_quote is None
    late = resolve_m1_tick(PLAN, (BAR,), (window,), entry_at=START, as_of=published)
    assert (late.reason, late.source, late.exit_side_ticks) == ("TARGET", "T0", 121)
    assert late.decided_at == published and late.ambiguous_minutes == 1
    assert late.execution_quote == window.quotes[1]


def test_partial_entry_minute_ignores_pre_entry_ticks() -> None:
    window = TickMinute(
        START,
        END,
        (
            ObservedQuote(START, 100, 101),
            ObservedQuote(START + timedelta(seconds=10), 121, 122),
            ObservedQuote(MID, 79, 80),
        ),
    )
    unresolved = resolve_m1_tick(PLAN, (BAR,), (), entry_at=MID, as_of=END)
    assert unresolved.missing == "PARTIAL_ENTRY_MINUTE"
    result = resolve_m1_tick(PLAN, (BAR,), (window,), entry_at=MID, as_of=END)
    assert (result.source, result.reason, result.exit_side_ticks) == ("T0", "STOP", 79)


def test_missing_minute_or_inconsistent_ticks_cannot_supply_a_fill() -> None:
    second = MinuteQuote(END, END + timedelta(minutes=1), 100, 121, 79, 1)
    gap = resolve_m1_tick(PLAN, (second,), (), entry_at=START, as_of=second.available_at)
    assert gap.missing == "M1_GAP" and gap.exit_side_ticks is None
    bad = TickMinute(START, END, (ObservedQuote(START, 100, 101),))
    mismatch = resolve_m1_tick(PLAN, (BAR,), (bad,), entry_at=START, as_of=END)
    assert mismatch.missing == "M1_T0_MISMATCH" and mismatch.exit_side_ticks is None
    with pytest.raises(ValueError, match="complete tick minute"):
        TickMinute(START, END, (ObservedQuote(END, 100, 101),))


def test_unambiguous_m1_execution_and_no_early_ohlc_access() -> None:
    bar = MinuteQuote(START, END, 100, 121, 99, 1)
    early = resolve_m1_tick(PLAN, (bar,), (), entry_at=START, as_of=MID)
    assert early.missing == "M1_NOT_CLOSED" and early.exit_side_ticks is None
    result = resolve_m1_tick(PLAN, (bar,), (), entry_at=START, as_of=END)
    assert (result.reason, result.source, result.exit_side_ticks) == ("TARGET", "M1", 120)


def test_stage_rankings_and_cache_preserve_reference_outcomes(tmp_path: Path) -> None:
    import json

    plans = {
        "A": replace(PLAN, fill_ticks=Decimal(101)),
        "B": replace(
            PLAN, fill_ticks=Decimal(101), stop_ticks=Decimal(70), target_ticks=Decimal(115)
        ),
    }
    tape = (
        ObservedQuote(START, 100, 101),
        ObservedQuote(MID, 116, 117),
        ObservedQuote(MID + timedelta(seconds=1), 121, 122),
        ObservedQuote(MID + timedelta(seconds=2), 79, 80),
    )
    window = TickMinute(START, END, tape)

    def evaluate() -> bytes:
        values = {}
        for name, plan in plans.items():
            first = resolve_m1_tick(plan, (BAR,), (), entry_at=START, as_of=END)
            second = resolve_m1_tick(plan, (BAR,), (window,), entry_at=START, as_of=END)
            values[name] = [asdict(first), asdict(second)]
        return json.dumps(values, default=str, sort_keys=True).encode()

    direct = evaluate()
    values = json.loads(direct)
    assert sum(row[0]["ambiguous_minutes"] > 0 for row in values.values()) == 1
    assert [values[book][0]["source"] for book in ("A", "B")] == ["SL_FIRST", "M1"]
    assert [values[book][1]["source"] for book in ("A", "B")] == ["T0", "M1"]

    def rank(stage: int) -> list[str]:
        return sorted(
            values, key=lambda book: Decimal(values[book][stage]["exit_side_ticks"]), reverse=True
        )

    assert rank(0) == ["B", "A"] and rank(1) == ["A", "B"]
    key = outcome_key(
        structure=structure_key(
            source="a" * 64, policy="b" * 64, version="c" * 64, stage="validation"
        ),
        signal="d" * 64,
        exits="e" * 64,
        costs="f" * 64,
        resolver="0" * 64,
    )
    cache = ResearchCache(tmp_path / "outcomes.sqlite")
    try:
        assert cache.get_or_compute(key, evaluate) == direct
        assert cache.get_or_compute(key, lambda: pytest.fail("Outcome cache must hit")) == direct
    finally:
        cache.close()


def test_ten_thousand_distinct_outcome_configs_match_cold_cache(tmp_path: Path) -> None:
    random = Random(390)  # noqa: S311 - reproducible synthetic inputs

    def digest(value: object) -> str:
        return hashlib.sha256(wire(value)).hexdigest()

    structure = structure_key(
        source=digest(asdict(BAR)),
        policy=digest("synthetic-policy"),
        version=digest("v1"),
        stage="validation",
    )
    signal = digest(asdict(PLAN.signal))
    costs = digest("synthetic-no-cost")
    resolver = digest("m1-conservative-v1")

    def unexpected_miss() -> bytes:
        pytest.fail("A previously recorded outcome should hit")

    cache = ResearchCache(tmp_path / "outcomes.sqlite")
    try:
        # Distinct stop/target pairs, with a reproducible randomized evaluation order.
        config_ids = random.sample(range(90 * 125), 10_000)
        for config in config_ids:
            stop_index, target_index = divmod(config, 125)
            plan = replace(
                PLAN, stop_ticks=Decimal(10 + stop_index), target_ticks=Decimal(101 + target_index)
            )
            key = outcome_key(
                structure=structure,
                signal=signal,
                exits=digest(asdict(plan)),
                costs=costs,
                resolver=resolver,
            )
            result = resolve_m1_tick(plan, (BAR,), (), entry_at=START, as_of=END)
            direct = wire(asdict(result))
            assert cache.get_or_compute(key, lambda outcome=direct: outcome) == direct
            assert cache.get_or_compute(key, unexpected_miss) == direct
        usage = cache.usage("outcome")
        assert (usage.hits, usage.misses) == (10_000, 10_000)
    finally:
        cache.close()

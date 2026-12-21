from uuid import UUID

import pytest

from packages.strategy_core.research_rules import ResearchRules
from packages.strategy_core.rule_experiment import RuleExperiment, run_experiment

KEY = UUID(int=7)


def bundle(prices, *, side="LONG", provenance="SYNTHETIC", through=3):
    def group(flag):
        return dict(combine="all", conditions=[dict(kind="structure", flag=flag, expected=True)])

    rules = ResearchRules.model_validate(
        dict(schema_version=1, entry=group("bos"), exit=group("choch"))
    )
    bars = []
    for i, price in enumerate(prices):
        stamp = f"2026-03-16T00:0{i}:00Z"
        bars.append(
            dict(
                closed_at=stamp,
                available_at=stamp,
                provenance=provenance,
                metrics=dict(close_ticks=price, atr_ticks=10, spread_ticks=2),
                structure=dict(bos=i == 0, choch=i == 2),
            )
        )
    body = RuleExperiment.model_validate(
        dict(
            side=side,
            fee_hundredths_each=25,
            slip_each=1,
            max_deviation=9,
            reward_atr=2,
            tape=dict(bars=bars, through=bars[through]["available_at"]),
        )
    )
    return run_experiment(KEY, rules, body)


@pytest.mark.parametrize(
    ("side", "tape"), [("LONG", [100, 101, 104, 108]), ("SHORT", [100, 99, 96, 92])]
)
def test_synthetic_dsl_executes_both_legs_on_next_quote_and_accounts_cost(side, tape):
    result = bundle(tape, side=side)
    assert result == bundle([*tape, 1], side=side)
    assert {t.portfolio for t in result.trades} == {"FIXED", "ATR"}
    for t in result.trades:
        assert t.entry_at.minute == 1 and t.exit_at.minute == 3 and t.reason == "OTHER_EXIT"
        assert t.total_cost_cash == 4.5 and t.net_cash == 2.5
    assert bundle(tape, side=side, through=0).pending_entries == 1
    assert bundle(tape, side=side, through=2).awaiting_exit_quotes == 1
    assert all(t.reason == "OPEN" for t in bundle(tape, side=side, through=2).trades)


def test_synthetic_dsl_protective_stop_precedes_exit_and_refuses_unverified():
    assert all(t.reason == "STOP" for t in bundle([100, 100, 103, 50]).trades)
    assert all(t.rejection == "ENTRY_DEVIATION" for t in bundle([100, 120, 121, 122]).trades)
    with pytest.raises(ValueError):
        bundle([100, 100, 100, 100], provenance="UNVERIFIED_DST")

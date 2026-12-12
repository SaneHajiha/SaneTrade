"""Reproduce the observed-spread Fixed analysis with hypothetical cost inputs."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from packages.strategy_core.costs import ObservedQuote, Scenario, estimate_cost
from packages.strategy_core.owner_policy import INITIAL_LOTS, PIP_SIZE_USD


def report() -> dict[str, object]:
    at = datetime(2026, 3, 16, tzinfo=UTC)
    findings = []
    for spread in (10, 15, 20, 25):
        for slippage, fee in ((0, Decimal(0)), (1, Decimal("3.5")), (3, Decimal(7))):
            scenario = Scenario("base", Decimal(1), slippage, slippage, fee, fee, timedelta())
            for side in ("LONG", "SHORT"):
                direction = 1 if side == "LONG" else -1
                entry = ObservedQuote(at, 340000, 340000 + spread)
                target = ObservedQuote(
                    at, 340000 + direction * 40, 340000 + direction * 40 + spread
                )
                estimate = estimate_cost(
                    scenario=scenario,
                    side=side,
                    signal_available_at=at,
                    entry=entry,
                    exit_quote=target,
                    tick_value_per_lot=Decimal(1),
                    lots=INITIAL_LOTS,
                    risk_cash=Decimal("0.20"),
                    rollovers=(),
                )
                findings.append(
                    {
                        "side": side,
                        "spread_ticks": spread,
                        "synthetic": True,
                        "initial_executable_room_ticks": 20 - spread - slippage,
                        "favorable_quote_ticks_until_target": 40 + spread + slippage,
                        "stop_reachable_on_initial_quote": spread + slippage >= 20,
                        "reference_move_costs": asdict(estimate),
                    }
                )
    return {
        "pip_size_usd": PIP_SIZE_USD,
        "initial_lots": INITIAL_LOTS,
        "anchor_status": "OPEN",
        "examined_anchor": "FILL_RELATIVE_RESEARCH_ONLY",
        "observed_spread_ticks": 15,
        "broker_commission": None,
        "broker_slippage": None,
        "missing_cost_reason": "No verified broker commission schedule or comparative fill history",
        "scenarios": findings,
    }


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, default=str, indent=2))

"""Reproducible demonstration with no access to production streams or jobs."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from random import Random
from typing import Literal

from pydantic import BaseModel

from packages.data.timebase import EventTimes
from packages.strategy_core.backtest import ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario, ScenarioName, estimate_cost
from packages.strategy_core.events import BarClosed
from packages.strategy_core.inference import cscv_pbo, deflated_sharpe, sharpe_evidence
from packages.strategy_core.probability import calibration
from packages.strategy_core.research_sampling import (
    Label,
    MonteCarloPolicy,
    anchored_walk_forward,
    simulate,
)
from packages.strategy_core.runs import RunPolicy, RunState
from packages.strategy_core.signals import Signal
from packages.strategy_core.structure import (
    BoxVersion,
    StructurePolicy,
    StructureState,
    step_structure,
)

PREVIEW_SPREAD_TICKS = 2
PREVIEW_COST = Scenario("base", Decimal(1), 0, 0, Decimal(1), Decimal(1), timedelta())


class Candle(BaseModel):
    time: int
    open: int
    high: int
    low: int
    close: int


class Frame(BaseModel):
    candle: Candle
    events: list[str]
    box_version: int | None
    box_lower: int | None
    box_upper: int | None
    box_created_time: int | None


class CostSensitivity(BaseModel):
    scenario: ScenarioName
    basis: Literal["SYNTHETIC"] = "SYNTHETIC"
    spread_multiplier: Decimal
    observed_spread_ticks: Decimal
    net_cash: Decimal
    total_cost_cash: Decimal
    break_even_ticks: Decimal


class ResearchPreview(BaseModel):
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"
    seed: int
    candidates: int
    observations: int
    splits: int
    pbo: float | None
    dsr: float | None
    brier: float
    baseline_brier: float
    walk_forward_test_sizes: list[int]
    monte_carlo_paths: int
    monte_carlo_r_interval: tuple[float, float]
    monte_carlo_drawdown_r95: float
    fixed_synthetic_net_r: Decimal | None
    atr_synthetic_net_r: Decimal | None
    cost_sensitivity: list[CostSensitivity]
    frames: list[Frame]


def _cost_sensitivity(start: datetime) -> list[CostSensitivity]:
    entry = ObservedQuote(start + PREVIEW_COST.entry_delay, 100, 100 + PREVIEW_SPREAD_TICKS)
    exit_quote = ObservedQuote(
        entry.available_at + timedelta(minutes=1), 120, 120 + PREVIEW_SPREAD_TICKS
    )
    cases: tuple[tuple[ScenarioName, Decimal], ...] = (
        ("low", Decimal(".5")),
        ("base", Decimal(1)),
        ("high", Decimal(2)),
    )
    rows = []
    for name, scale in cases:
        result = estimate_cost(
            scenario=replace(PREVIEW_COST, name=name, spread_multiplier=scale),
            side="LONG",
            signal_available_at=start,
            entry=entry,
            exit_quote=exit_quote,
            tick_value_per_lot=Decimal(1),
            lots=Decimal(1),
            risk_cash=Decimal(20),
            rollovers=(),
        )
        rows.append(
            CostSensitivity(
                scenario=name,
                spread_multiplier=scale,
                observed_spread_ticks=Decimal(PREVIEW_SPREAD_TICKS),
                net_cash=result.net_cash,
                total_cost_cash=result.total_cost_cash,
                break_even_ticks=result.break_even_move_ticks,
            )
        )
    return rows


@lru_cache(maxsize=1)
def build_preview() -> ResearchPreview:
    seed = 247
    rng = Random(seed)  # noqa: S311 - reproducible synthetic observations
    candidates = tuple(tuple(rng.gauss(0, 1) for _ in range(96)) for _ in range(16))
    result = cscv_pbo(candidates, blocks=8)
    stats = sharpe_evidence(candidates[0])
    dsr = (
        deflated_sharpe(stats, effective_n=96, independent_trials=16, null_sharpe_sd=0.1)
        if stats is not None
        else None
    )
    pairs = [(0.2, i < 20) for i in range(100)] + [(0.8, i < 80) for i in range(100)]
    scored = calibration(pairs, training_base_rate=0.5, bins=5, minimum=100)
    if scored is None:
        raise RuntimeError("Invalid synthetic calibration example")
    start = datetime(2026, 3, 16, tzinfo=UTC)
    labels = tuple(
        Label(start + timedelta(days=index), start + timedelta(days=index + 2))
        for index in range(96)
    )
    folds = anchored_walk_forward(labels, minimum_train=32, test_size=16, purge=timedelta(days=1))
    simulation = simulate(
        tuple(0.1 * item for item in candidates[0]),
        MonteCarloPolicy(10_000, 24, 4, seed, 0.02, 0.01, 0.02, 0.01, 0.1),
        workers=1,
    )
    fixed, atr = tick_backtest(
        (Signal("synthetic-fixture", start, "LONG", 1, "trend", Decimal(100), Decimal(120)),),
        tuple(
            ObservedQuote(start + timedelta(seconds=index), price, price + PREVIEW_SPREAD_TICKS)
            for index, price in enumerate((99, 110, 142), start=1)
        ),
        scenario=PREVIEW_COST,
        account=ResearchAccount(Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(8)),
        pip_size=Decimal("0.01"),
        entry_atr_ticks={"synthetic-fixture": Decimal(4)},
        atr_reward_multiple=Decimal(2),
        rollovers=(),
    )
    return ResearchPreview(
        seed=seed,
        candidates=len(candidates),
        observations=len(candidates[0]),
        splits=result.evaluated_splits,
        pbo=result.probability,
        dsr=dsr.probability if dsr else None,
        brier=scored.brier,
        baseline_brier=scored.baseline_brier,
        walk_forward_test_sizes=[len(fold.test) for fold in folds],
        monte_carlo_paths=simulation.paths,
        monte_carlo_r_interval=simulation.expected_r_interval_95,
        monte_carlo_drawdown_r95=simulation.drawdown_r_95th,
        fixed_synthetic_net_r=fixed.net_r,
        atr_synthetic_net_r=atr.net_r,
        cost_sensitivity=_cost_sensitivity(start),
        frames=_frames(),
    )


def _frames() -> list[Frame]:
    start = datetime(2026, 3, 16, tzinfo=UTC)
    duration = timedelta(hours=4)
    policy = StructurePolicy(
        RunPolicy("B", 5, Decimal("0.1"), "immediate_prev", False, None, None, False),
        "G1",
        "count_as_bos",
        "wick",
        None,
        None,
        None,
    )
    frames: list[Frame] = []
    state = StructureState()
    tape = (
        (60, 67, 55, 60),
        (60, 70, 47, 50),
        (60, 84, 55, 80),
        (79, 87, 72, 81),
        (81, 85, 78, 82),
    )
    for index, (opening, high, low, close) in enumerate(tape):
        stamp = start + duration * index
        times = EventTimes(stamp, stamp, stamp)
        bar = BarClosed(times, stamp - duration, opening, high, low, close)
        if index == 0:
            initial = BoxVersion(1, "DOWN", 50, 80, Decimal(65), None, stamp, 1)
            state = StructureState(runs=RunState(1, bar), trend="DOWN", active=initial, version=1)
            events: list[str] = []
        else:
            state, observed = step_structure(state, bar, policy, atr_ticks=None)
            events = [event.kind for event in observed]
        box = state.active
        frames.append(
            Frame(
                candle=Candle(
                    time=int(stamp.timestamp()), open=opening, high=high, low=low, close=close
                ),
                events=events,
                box_version=box.version if box else None,
                box_lower=box.lower if box else None,
                box_upper=box.upper if box else None,
                box_created_time=int(box.created_at.timestamp()) if box else None,
            )
        )
    return frames

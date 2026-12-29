from dataclasses import asdict

import pytest

from packages.strategy_core.execution_lifecycle_simulation import (
    SimulationEvent,
    SimulationState,
    reduce_simulation,
)


def test_mock_timeout_restart_and_explicit_reconciliation_never_duplicate():
    begin = SimulationEvent("first", "case-one", "BEGIN")
    timeout = SimulationEvent("second", "case-one", "TIMEOUT")
    state = reduce_simulation(reduce_simulation(SimulationState(), begin), timeout)
    assert state.phase == "UNKNOWN"
    restarted = SimulationState(**asdict(state))
    assert reduce_simulation(restarted, timeout) is restarted
    with pytest.raises(ValueError, match="unresolved"):
        reduce_simulation(restarted, SimulationEvent("third", "case-two", "BEGIN"))
    state = reduce_simulation(restarted, SimulationEvent("fourth", "case-one", "NO_EFFECT"))
    assert state.phase == "RESOLVED"
    assert (
        reduce_simulation(state, SimulationEvent("fifth", "case-two", "BEGIN")).phase
        == "AWAITING_EVIDENCE"
    )


def test_mock_unprotected_partial_exposure_halts_and_stays_halted_during_review():
    begun = reduce_simulation(SimulationState(), SimulationEvent("1", "fixture", "BEGIN"))
    state = reduce_simulation(begun, SimulationEvent("2", "fixture", "PARTIAL", protected=False))
    assert state.phase == "PARTIAL" and state.halted and state.protection_required
    unresolved = reduce_simulation(state, SimulationEvent("3", "fixture", "TIMEOUT"))
    with pytest.raises(ValueError, match="without exposure"):
        reduce_simulation(unresolved, SimulationEvent("4", "fixture", "NO_EFFECT"))
    state = reduce_simulation(
        unresolved, SimulationEvent("5", "fixture", "COMPLETE", protected=True)
    )
    assert state.phase == "RESOLVED" and state.halted and not state.protection_required
    with pytest.raises(ValueError, match="halted"):
        reduce_simulation(state, SimulationEvent("6", "another", "BEGIN"))

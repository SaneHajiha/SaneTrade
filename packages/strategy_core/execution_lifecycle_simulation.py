"""Pure CX-130/131 lifecycle exercises. No transport, account or execution capability."""

from dataclasses import dataclass, replace
from typing import Literal

type Phase = Literal["IDLE", "AWAITING_EVIDENCE", "UNKNOWN", "PARTIAL", "RESOLVED"]
type Observation = Literal["BEGIN", "TIMEOUT", "PARTIAL", "COMPLETE", "NO_EFFECT", "HALT"]


@dataclass(frozen=True)
class SimulationState:
    case_id: str | None = None
    phase: Phase = "IDLE"
    halted: bool = False
    protection_required: bool = False
    exposure_seen: bool = False
    started: tuple[str, ...] = ()
    consumed: tuple[str, ...] = ()


@dataclass(frozen=True)
class SimulationEvent:
    event_id: str
    case_id: str
    observation: Observation
    protected: bool | None = None
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"

    def __post_init__(self) -> None:
        if not self.event_id or not self.case_id or self.provenance != "SYNTHETIC":
            raise ValueError("Synthetic event and case identities are required")
        if (self.observation in ("PARTIAL", "COMPLETE")) != (self.protected is not None):
            raise ValueError("Only a simulated exposure observation states protection")


def reduce_simulation(state: SimulationState, event: SimulationEvent) -> SimulationState:
    """Apply one observation without retrying an ambiguous outcome."""
    if event.event_id in state.consumed:
        return state
    if event.observation == "BEGIN":
        if (
            state.halted
            or state.phase not in ("IDLE", "RESOLVED")
            or event.case_id in state.started
        ):
            raise ValueError("The simulation cannot start a second unresolved or halted case")
        next_state = SimulationState(
            case_id=event.case_id,
            phase="AWAITING_EVIDENCE",
            started=(*state.started, event.case_id),
        )
    elif event.observation == "HALT":
        next_state = replace(state, halted=True)
    else:
        if event.case_id != state.case_id or state.phase in ("IDLE", "RESOLVED"):
            raise ValueError("Evidence must belong to the unresolved case")
        if event.observation == "TIMEOUT":
            next_state = replace(state, phase="UNKNOWN")
        elif event.observation == "NO_EFFECT":
            if state.phase != "UNKNOWN" or state.exposure_seen:
                raise ValueError(
                    "No-effect reconciliation requires an ambiguous case without exposure"
                )
            next_state = replace(state, phase="RESOLVED")
        elif event.observation in ("PARTIAL", "COMPLETE"):
            missing = event.protected is False
            next_state = replace(
                state,
                phase="PARTIAL" if event.observation == "PARTIAL" else "RESOLVED",
                halted=state.halted or missing,
                protection_required=missing,
                exposure_seen=True,
            )
        else:
            raise ValueError("Unsupported simulation observation")
    return replace(next_state, consumed=(*state.consumed, event.event_id))

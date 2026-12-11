"""Causal structure replay, portable checkpoint identities, and explicit revisions."""

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal

from packages.data.timebase import utc
from packages.strategy_core.events import BarClosed
from packages.strategy_core.geometry import PriorRange
from packages.strategy_core.structure import (
    StructureEvent,
    StructurePolicy,
    StructureState,
    step_structure,
    wire,
)


@dataclass(frozen=True)
class ReplayInput:
    bar: BarClosed
    available_at: datetime
    atr_ticks: Decimal | None = None
    prior_range: PriorRange | None = None

    def __post_init__(self) -> None:
        normalized = utc(self.available_at)
        if normalized != self.bar.times.available_at:
            raise ValueError("Bar and feature availability must share the causal boundary")
        object.__setattr__(self, "available_at", normalized)


@dataclass(frozen=True)
class Checkpoint:
    state: StructureState
    processed: int
    policy_hash: str
    input_hash: str
    last_available: datetime | None


@dataclass(frozen=True)
class ReplayResult:
    checkpoint: Checkpoint
    events: tuple[StructureEvent, ...]


def _chain(old_hash: str, item: ReplayInput) -> str:
    return hashlib.sha256(bytes.fromhex(old_hash) + wire(asdict(item))).hexdigest()


def initial(policy: StructurePolicy, state: StructureState | None = None) -> Checkpoint:
    return Checkpoint(
        state or StructureState(),
        0,
        hashlib.sha256(wire(asdict(policy))).hexdigest(),
        hashlib.sha256(b"sanetrade-replay-v1").hexdigest(),
        None,
    )


def replay(
    inputs: Iterable[ReplayInput],
    policy: StructurePolicy,
    *,
    through: datetime,
    resume: Checkpoint | None = None,
) -> ReplayResult:
    base = initial(policy)
    if resume is not None and not hmac.compare_digest(base.policy_hash, resume.policy_hash):
        raise ValueError("Replay checkpoint uses a different parameter policy")
    current = resume or base
    since = utc(through)
    if current.last_available is not None and since < current.last_available:
        raise ValueError("Cutoff predates the replay checkpoint")
    output: list[StructureEvent] = []
    for item in inputs:
        if item.available_at > since:
            break
        if current.last_available is not None and item.available_at < current.last_available:
            raise ValueError("Replay stream is not in availability order")
        state, events = step_structure(
            current.state,
            item.bar,
            policy,
            atr_ticks=item.atr_ticks,
            prior_range=item.prior_range,
        )
        current = Checkpoint(
            state,
            current.processed + 1,
            current.policy_hash,
            _chain(current.input_hash, item),
            item.available_at,
        )
        output.extend(events)
    return ReplayResult(current, tuple(output))


@dataclass(frozen=True)
class RevisedReplay:
    announced_at: datetime
    invalidated_from: datetime
    data_version: str
    original_events_unchanged: tuple[StructureEvent, ...]
    recomputed_history: ReplayResult


def revise(
    original: tuple[ReplayInput, ...],
    replacement: ReplayInput,
    announced_at: datetime,
    version: str,
    policy: StructurePolicy,
) -> RevisedReplay:
    """Rebuild a retrospective view without relabeling historical emissions as live."""
    announcement = utc(announced_at)
    index = next(
        (
            i
            for i, item in enumerate(original)
            if item.bar.times.event_time == replacement.bar.times.event_time
        ),
        None,
    )
    if (
        index is None
        or not version
        or replacement.available_at >= announcement
        or replacement.available_at != original[index].available_at
    ):
        raise ValueError("Revision must identify a known older observation with explicit version")
    before = replay(original, policy, through=announcement)
    corrected = original[:index] + (replacement,) + original[index + 1 :]
    return RevisedReplay(
        announcement,
        replacement.bar.times.event_time,
        version,
        before.events,
        replay(corrected, policy, through=announcement),
    )

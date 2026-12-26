"""Reconcile repeated observations inside a single trusted clock segment."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class ObservedTick:
    source_time_ms: int
    raw_payload: bytes


def merge_overlapping_batches(
    batches: Iterable[Iterable[ObservedTick]],
) -> tuple[ObservedTick, ...]:
    """Keep the maximum observed multiplicity of each exact row in any snapshot.

    The caller must select one clock segment and filter incomplete boundary seconds.
    Raw snapshots retain original arrival order independently of this derived view.
    """
    observed: Counter[ObservedTick] = Counter()
    for batch in batches:
        observed |= Counter(batch)
    return tuple(sorted(observed.elements()))

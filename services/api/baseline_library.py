"""Read-only, bounded synthetic strategy library preview."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel

from packages.strategy_core.baseline_contest import experiment
from packages.strategy_core.replay_benchmarks import ReplaySummary


class BaselineLibrary(BaseModel):
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"
    summaries: dict[str, ReplaySummary]
    adjusted_tails: dict[str, Decimal | None]
    decision: Literal["NO_CANDIDATE"] = "NO_CANDIDATE"


@lru_cache(maxsize=1)
def library_result() -> BaselineLibrary:
    result = experiment(seed=247, repetitions=30, extended=True)
    return BaselineLibrary.model_validate(
        {
            "summaries": result["baseline_summaries"],
            "adjusted_tails": result["synthetic_holm_adjusted_tails"],
        }
    )

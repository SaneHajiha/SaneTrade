"""Persist a bounded synthetic contest in the existing preregistered trial journal."""

import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from packages.strategy_core.baseline_contest import experiment
from services.api.trial_ledger import Hypothesis, Trial, preregister, record_trial


def _digest(document: object) -> str:
    return hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _code_digest() -> str:
    root = Path(__file__).resolve().parents[2] / "packages" / "strategy_core"
    return _digest(
        {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.glob("*.py"))
        }
    )


def registered_contest(
    engine: Engine, key: UUID, actor: UUID, *, seed: int, repetitions: int, extended: bool
) -> dict[str, object]:
    code = _code_digest()
    if not 0 <= seed < 2**63 - 8 or not 1 <= repetitions <= 2000:
        raise ValueError("Invalid synthetic contest parameters")
    definition = Hypothesis(
        provenance="SYNTHETIC",
        statement="Bounded matched-entry experiment with identical simulated exit and cost rules",
        objective="Exploratory Holm-adjusted matched-entry tail; no promotion",
        dataset_sha256=_digest({"generator_code": code, "seed": seed, "inputs": "SYNTHETIC"}),
        evaluation_policy_sha256=_digest(
            {
                "code": code,
                "seed": seed,
                "repetitions": repetitions,
                "extended": extended,
            }
        ),
    )
    with engine.begin() as conn:
        preregistration = preregister(conn, key, actor, definition)
    observed = set[UUID]()

    def record(name: str, draw: int | None, seed_stream: int) -> None:
        trial = Trial(
            fold="synthetic-baseline-library",
            stage="train",
            seed=seed_stream,
            code_sha256=code,
            parameter_sha256=_digest({"strategy": name, "draw": draw}),
        )
        with engine.begin() as conn:
            observed.add(record_trial(conn, uuid4(), actor, key, "manual", trial))

    result = experiment(seed, repetitions, extended=extended, record=record)
    with engine.connect() as conn:
        count = conn.scalar(
            text(
                "SELECT count(*) FROM research_trials WHERE hypothesis=:key AND researcher=:actor"
            ),
            {"key": key, "actor": actor},
        )
    if count != len(observed):
        raise RuntimeError("Contest replay and persisted logical trials disagree")
    return result | {
        "hypothesis_id": str(key),
        "preregistration_sha256": preregistration,
        "n_trials": count,
        "n_eff": None,
        "n_eff_reason": "Synthetic exploratory contest; no independent return sample",
    }

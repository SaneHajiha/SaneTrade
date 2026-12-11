"""PostgreSQL Optuna coordinator for preregistered deterministic training candidates."""

import hashlib
import json
import math
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from time import monotonic

import optuna
from optuna.trial import TrialState
from sqlalchemy import create_engine, text

type Candidate = tuple[float, ...]
type Evaluator = Callable[[Candidate, tuple[float, ...]], float]


@dataclass(frozen=True)
class Plan:
    study_name: str
    stage: str
    source_sha256: str
    evaluator_sha256: str
    seed: int
    candidates: tuple[Candidate, ...]
    pilot_size: int
    screen_sha256: str | None = None
    minimum_screen_score: float | None = None

    def identity(self, sample: tuple[float, ...]) -> str:
        body = (
            self.study_name,
            self.stage,
            self.source_sha256,
            self.evaluator_sha256,
            self.seed,
            self.candidates,
            self.pilot_size,
            self.screen_sha256,
            self.minimum_screen_score,
            sample,
        )
        return hashlib.sha256(
            json.dumps(body, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()


@dataclass(frozen=True)
class Section:
    identity: str
    completed: int
    failed: int
    pilot_complete: bool
    best: float | None
    pruned: int
    cancelled: bool
    scores_sha256: str


@dataclass(frozen=True)
class Control:
    budget: int
    workers: int
    deadline: float
    expand: bool
    cancel: Callable[[], bool] | None
    screen: Evaluator | None


def _validate(plan: Plan, sample: tuple[float, ...], budget: int, workers: int) -> None:
    if not plan.study_name or plan.stage not in {"train", "validation"}:
        raise ValueError("Optimization has no out-of-sample or holdout input mode")
    if not 1 <= plan.pilot_size <= min(1000, len(plan.candidates)):
        raise ValueError("A bounded pilot must fit the candidate grid")
    if (
        not 1 <= len(plan.candidates) <= 100_000
        or not 1 <= budget <= 1000
        or not 1 <= workers <= 16
    ):
        raise ValueError("Grid, invocation budget or worker cap is outside the permitted range")
    if len(set(plan.candidates)) != len(plan.candidates):
        raise ValueError("Candidate parameters must be unique")
    if (
        not 1 <= len(sample) <= 1_000_000
        or not all(math.isfinite(value) for value in sample)
        or not all(
            1 <= len(row) <= 128 and all(math.isfinite(item) for item in row)
            for row in plan.candidates
        )
    ):
        raise ValueError("Research inputs must be finite")
    for fingerprint in (plan.source_sha256, plan.evaluator_sha256):
        if len(fingerprint) != 64 or set(fingerprint) - set("0123456789abcdef"):
            raise ValueError("Research fingerprints must be SHA-256")


def _score(work: tuple[Evaluator, Candidate, tuple[float, ...]]) -> float:
    evaluator, params, sample = work
    value = evaluator(params, sample)
    if not math.isfinite(value):
        raise ValueError("Objective returned a nonfinite value")
    return value


def run_section(
    dsn: str,
    plan: Plan,
    sample: tuple[float, ...],
    evaluator: Evaluator,
    *,
    budget: int,
    workers: int,
    max_seconds: float,
    expand_after_pilot: bool = False,
    cancel: Callable[[], bool] | None = None,
    screen: Evaluator | None = None,
) -> Section:
    _validate(plan, sample, budget, workers)
    if not 0 < max_seconds <= 600:
        raise ValueError("Use a bounded invocation timeout")
    if screen is None:
        if plan.screen_sha256 is not None or plan.minimum_screen_score is not None:
            raise ValueError("The preregistered pruning inputs are missing")
    elif (
        plan.screen_sha256 is None
        or len(plan.screen_sha256) != 64
        or set(plan.screen_sha256) - set("0123456789abcdef")
        or plan.minimum_screen_score is None
        or not math.isfinite(plan.minimum_screen_score)
    ):
        raise ValueError("Pruning needs a pinned screening objective and finite threshold")
    identity = plan.identity(sample)
    engine = create_engine(dsn, hide_parameters=True, pool_pre_ping=True)
    if engine.dialect.name != "postgresql":
        engine.dispose()
        raise ValueError("Research coordination requires PostgreSQL")
    try:
        with engine.connect() as connection:
            has_lock = connection.scalar(
                text("SELECT pg_try_advisory_lock(hashtextextended(:study, 801))"),
                {"study": plan.study_name},
            )
            if not has_lock:
                raise RuntimeError("The study already has a running coordinator")
            try:
                return _run_locked(
                    dsn,
                    plan,
                    sample,
                    evaluator,
                    identity=identity,
                    control=Control(
                        budget,
                        workers,
                        monotonic() + max_seconds,
                        expand_after_pilot,
                        cancel,
                        screen,
                    ),
                )
            finally:
                connection.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:study, 801))"),
                    {"study": plan.study_name},
                )
    finally:
        engine.dispose()


def _run_locked(
    dsn: str,
    plan: Plan,
    sample: tuple[float, ...],
    evaluator: Evaluator,
    *,
    identity: str,
    control: Control,
) -> Section:
    storage = optuna.storages.RDBStorage(dsn, engine_kwargs={"hide_parameters": True})
    try:
        return _advance(
            storage,
            plan,
            sample,
            evaluator,
            identity=identity,
            control=control,
        )
    finally:
        storage.engine.dispose()


def _advance(
    storage: optuna.storages.RDBStorage,
    plan: Plan,
    sample: tuple[float, ...],
    evaluator: Evaluator,
    *,
    identity: str,
    control: Control,
) -> Section:
    study = optuna.create_study(
        storage=storage,
        study_name=plan.study_name,
        direction="maximize",
        load_if_exists=True,
        sampler=optuna.samplers.RandomSampler(seed=plan.seed),
        pruner=(
            optuna.pruners.ThresholdPruner(lower=plan.minimum_screen_score)
            if control.screen is not None
            else optuna.pruners.NopPruner()
        ),
    )
    trials = study.get_trials(deepcopy=False)
    saved = study.user_attrs.get("research_identity")
    if saved is not None and saved != identity or saved is None and trials:
        raise ValueError("Cannot resume a study with different preregistered inputs")
    if saved is None:
        study.set_user_attr("research_identity", identity)
    successes: dict[int, float] = {}
    pruned: set[int] = set()
    failed = 0
    pending: dict[int, int] = {}
    for row in trials:
        index = row.user_attrs.get("candidate_index")
        if type(index) is not int or not 0 <= index < len(plan.candidates):
            raise ValueError("Unknown study candidate")
        if row.state == TrialState.COMPLETE and row.value is not None:
            if index in successes:
                raise ValueError("Duplicate completed candidate")
            successes[index] = row.value
        elif row.state == TrialState.RUNNING:
            study.tell(row.number, state=TrialState.FAIL)
            failed += 1
        elif row.state == TrialState.WAITING:
            if index in pending:
                raise ValueError("Duplicate waiting candidate")
            pending[index] = row.number
        elif row.state == TrialState.FAIL:
            failed += 1
        elif row.state == TrialState.PRUNED:
            if index in pruned:
                raise ValueError("Duplicate pruned candidate")
            pruned.add(index)
    settled = successes.keys() | pruned
    pilot_complete = set(range(plan.pilot_size)) <= settled
    if settled & pending.keys() or successes.keys() & pruned:
        raise ValueError("A terminal candidate is duplicated")
    if control.expand and not pilot_complete:
        raise RuntimeError("Full search requires a completed pilot on the same identity")
    cap = len(plan.candidates) if control.expand else plan.pilot_size
    if any(i >= cap for i in pending):
        raise ValueError("Resume pending full-search trials using the same scope")
    order = sorted(pending, key=pending.__getitem__)
    order.extend(i for i in range(cap) if i not in settled and i not in pending)
    missing = order[: control.budget]
    cancelled = False
    with ProcessPoolExecutor(max_workers=control.workers) as pool:
        for offset in range(0, len(missing), control.workers):
            cancelled = monotonic() >= control.deadline or (
                control.cancel is not None and control.cancel()
            )
            if cancelled:
                break
            active = []
            for index in missing[offset : offset + control.workers]:
                if index not in pending:
                    study.enqueue_trial(
                        {"candidate_index": index}, user_attrs={"candidate_index": index}
                    )
                trial = study.ask()
                queued = trial.suggest_int("candidate_index", 0, len(plan.candidates) - 1)
                if queued != index:
                    study.tell(trial, state=TrialState.FAIL)
                    raise ValueError("Queued trial does not match the preregistered order")
                stage_evaluator = control.screen or evaluator
                active.append(
                    (
                        index,
                        trial,
                        pool.submit(_score, (stage_evaluator, plan.candidates[index], sample)),
                    )
                )
            promotions = []
            for index, trial, future in active:
                try:
                    value = future.result()
                except (ArithmeticError, ValueError):
                    study.tell(trial, state=TrialState.FAIL)
                    failed += 1
                else:
                    if control.screen is None:
                        study.tell(trial, value)
                        successes[index] = value
                    else:
                        trial.report(value, 0)
                        if trial.should_prune():
                            study.tell(trial, state=TrialState.PRUNED)
                            pruned.add(index)
                        else:
                            promotions.append(
                                (
                                    index,
                                    trial,
                                    pool.submit(
                                        _score, (evaluator, plan.candidates[index], sample)
                                    ),
                                )
                            )
            for index, trial, future in promotions:
                try:
                    value = future.result()
                except (ArithmeticError, ValueError):
                    study.tell(trial, state=TrialState.FAIL)
                    failed += 1
                else:
                    study.tell(trial, value)
                    successes[index] = value
    return Section(
        identity,
        len(successes),
        failed,
        set(range(plan.pilot_size)) <= (successes.keys() | pruned),
        max(successes.values(), default=None),
        len(pruned),
        cancelled,
        hashlib.sha256(
            json.dumps(sorted(successes.items()), separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest(),
    )

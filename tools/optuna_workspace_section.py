"""Bounded isolated Optuna GridSampler over the synthetic workspace objective."""

import json
import sys
from pathlib import Path

import optuna

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.strategy_core.synthetic_workspace import simulate  # noqa: E402


def objectives(fixed, atr):
    return None if fixed is None or atr is None else (float(fixed), float(atr))


def section(plan):
    if optuna.__version__ != "4.9.0":
        raise RuntimeError("ADR-017 requires the locked optional runtime")
    optuna.logging.set_verbosity(optuna.logging.ERROR)
    history = plan["history"]
    end = plan["end"]
    if not 0 <= len(history) < end <= min(100, len(history) + 25):
        raise ValueError("Invalid pilot budget")
    if plan.get("sampler") == "optuna_rules":
        if end > 20 or end - len(history) > 5:
            raise ValueError("Invalid rule sweep budget")
        # No candle, secret or strategy leaves the application. Grid order does
        # not depend on the objective. Reconstruct the completed prefix, then
        # ask for distinct parameters for the next checkpoint.
        sampler = optuna.samplers.GridSampler({"reward": list(range(1, 21))}, seed=plan["seed"])
        study = optuna.create_study(sampler=sampler, directions=["maximize", "maximize"])
        indices = []
        for i in range(end):
            trial = study.ask()
            reward = trial.suggest_int("reward", 1, 20)
            if i < len(history):
                if history[i]["index"] != reward:
                    raise ValueError("Altered grid prefix")
                result = objectives(history[i]["fixed_net_r"], history[i]["atr_net_r"])
                if result is None:
                    study.tell(trial, state=optuna.trial.TrialState.PRUNED)
                else:
                    study.tell(trial, result)
            else:
                indices.append(reward)
        return indices
    # Same lexicographic product and seeded permutation as [0..999].
    # GridSampler compares all prior search spaces after each trial. Store 30
    # digit values instead of copying and comparing 1,000 values per trial.
    digits = ("a", "b", "c")
    sampler = optuna.samplers.GridSampler({k: list(range(10)) for k in digits}, seed=plan["seed"])
    study = optuna.create_study(sampler=sampler, directions=["maximize", "maximize"])
    results = []

    def objective(trial):
        index = sum(trial.suggest_int(k, 0, 9) * 10 ** (2 - i) for i, k in enumerate(digits))
        if trial.number < len(history):
            point = history[trial.number]
            if point["index"] != index:
                raise ValueError("Checkpoint does not match the seeded sampler")
            fixed_r, atr_r = point["fixed_net_r"], point["atr_net_r"]
        else:
            fixed, atr = simulate(plan["seed"], index, **plan["costs"])
            fixed_r, atr_r = fixed.net_r, atr.net_r
            results.append({"index": index, "atr_net_r": atr_r, "fixed_net_r": fixed_r})
        value = objectives(fixed_r, atr_r)
        if value is None:
            raise optuna.TrialPruned()
        return value

    study.optimize(objective, n_trials=end, n_jobs=1)
    return results


if __name__ == "__main__":
    print(json.dumps(section(json.load(sys.stdin)), default=str, allow_nan=False))

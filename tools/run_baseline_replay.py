"""Run the shared synthetic strategy contest from the command line."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from packages.strategy_core.baseline_contest import experiment
from services.api.baseline_ledger import registered_contest
from services.api.db import connect
from services.api.settings import Settings

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--repetitions", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--hypothesis", type=UUID)
    parser.add_argument("--researcher", type=UUID)
    args = parser.parse_args()
    if (args.hypothesis is None) != (args.researcher is None):
        parser.error("--hypothesis and --researcher must be supplied together")
    if args.hypothesis is None:
        report = experiment(args.seed, args.repetitions, extended=args.extended)
    else:
        engine = connect(Settings())
        if engine is None:
            parser.error("Registered contests require the configured PostgreSQL ledger")
        try:
            report = registered_contest(
                engine,
                args.hypothesis,
                args.researcher,
                seed=args.seed,
                repetitions=args.repetitions,
                extended=args.extended,
            )
        finally:
            engine.dispose()
    args.output.write_text(
        json.dumps(report, default=str, indent=2) + "\n",
        encoding="utf-8",
    )

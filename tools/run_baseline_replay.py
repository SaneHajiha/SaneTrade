"""Run the shared synthetic strategy contest from the command line."""

import argparse
import json
from pathlib import Path

from packages.strategy_core.baseline_contest import experiment

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--repetitions", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(experiment(args.seed, args.repetitions), default=str, indent=2) + "\n",
        encoding="utf-8",
    )

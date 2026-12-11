"""Time the synthetic reference backtest with checkpoint recovery on the workstation."""

import argparse
import hashlib
import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from services.api.workspace import Draft, _score


def _section(start: int, end: int, previous: str) -> str:
    digest = hashlib.sha256(bytes.fromhex(previous))
    for candidate in range(start, end):
        spread = candidate % 7
        fee = (candidate // 7) % 11
        atr = (candidate // 77) % 7 + 2
        seed = 247 + candidate // 539
        draft = Draft(
            title="benchmark",
            spread_ticks=spread,
            fee_minor=fee,
            atr_ticks=atr,
        )
        observed = _score(draft, seed, candidate % 1000)
        digest.update(observed.model_dump_json().encode())
    return digest.hexdigest()


def benchmark(max_trials: int) -> dict[str, object]:
    records: list[dict[str, object]] = []
    with TemporaryDirectory(prefix="sanetrade-research-benchmark-") as work:
        checkpoint = Path(work) / "checkpoint.json"
        origin = "0" * 64
        checkpoint.write_text(json.dumps({"position": 0, "sha256": origin}), encoding="utf-8")
        for limit in (1000, 10000, 100000):
            if limit > max_trials or (
                limit == 100000 and float(str(records[-1]["wall_seconds"])) > 18
            ):
                break
            read_start = perf_counter()
            payload = json.loads(checkpoint.read_text(encoding="utf-8"))
            recovery_read = perf_counter() - read_start
            previous = payload["position"]
            cpu, wall = process_time(), perf_counter()
            end_digest = _section(previous, limit, payload["sha256"])
            seconds, consumed = perf_counter() - wall, process_time() - cpu
            start = perf_counter()
            checkpoint.write_text(
                json.dumps({"position": limit, "sha256": end_digest}), encoding="utf-8"
            )
            save_seconds = perf_counter() - start
            records.append(
                {
                    "recovered_from": previous,
                    "position": limit,
                    "processed": limit - previous,
                    "wall_seconds": seconds,
                    "cpu_seconds": consumed,
                    "trials_per_second": (limit - previous) / seconds,
                    "checkpoint_read_seconds": recovery_read,
                    "checkpoint_write_seconds": save_seconds,
                    "checkpoint_bytes": checkpoint.stat().st_size,
                    "sha256_at_checkpoint": end_digest,
                }
            )
        if _section(0, 1000, origin) != records[0]["sha256_at_checkpoint"]:
            raise RuntimeError("Independent replay did not reproduce the first benchmark segment")
    return {
        "provenance": "SYNTHETIC",
        "platform": platform.platform(),
        "scope": "reference_tick_backtest_without_postgres_or_market_io",
        "stage_results": records,
        "100k_gate_seconds_on_9000": 18,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-trials", type=int, choices=(1000, 10000, 100000), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(benchmark(args.max_trials), indent=2) + "\n",
        encoding="utf-8",
    )

"""Measure local filesystem reads and the full fill/exit/cost loop on synthetic quotes."""

import argparse
import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from pydantic import TypeAdapter

from packages.strategy_core.backtest import ReplayTrade, ResearchAccount, tick_backtest
from packages.strategy_core.costs import Scenario
from packages.strategy_core.signals import Signal
from services.api.quote_chunks import EPOCH, QuoteChunks
from tools.pack_quote_chunks import _replace, pack


def benchmark(limit: int) -> dict[str, object]:
    wire = TypeAdapter(tuple[ReplayTrade, ...])
    start = 1_773_619_200_000_000
    at = EPOCH + timedelta(microseconds=start)
    tick_rows = (
        (start, 339800, 339815, 2),
        (start + 1_000_000, 339790, 339806, 6),
        (start + 3_000_000, 339700, 339716, 2),
        (start + 5_000_000, 341000, 341015, 6),
    )
    results = []
    with TemporaryDirectory(prefix="sanetrade-io-bench-") as work:
        root = Path(work)
        tape = root / "synthetic.ndjson"
        payload = "".join(json.dumps(row) + "\n" for row in tick_rows).encode()
        tape.write_bytes(payload)
        witness = pack(tape, root, hashlib.sha256(payload).hexdigest())
        account = ResearchAccount(
            Decimal("0.01"), Decimal(1), Decimal("0.01"), Decimal(1000), Decimal(100)
        )
        signal = Signal(
            "synthetic",
            at,
            "SHORT",
            1,
            "trend",
            Decimal(339800),
            Decimal(340500),
            Decimal(340000),
        )
        checkpoint = root / "trial-checkpoint.json"
        _replace(checkpoint, json.dumps({"next": 0, "sha256": "0" * 64}).encode())
        for boundary in (1_000, 10_000, 100_000):
            if boundary > limit:
                break
            previous = json.loads(checkpoint.read_text(encoding="utf-8"))
            wall, cpu = perf_counter(), process_time()
            settled = 0
            for index in range(previous["next"], boundary):
                scenario = Scenario(
                    "base",
                    Decimal(1),
                    index % 4,
                    (index // 4) % 4,
                    Decimal(index % 97) / 10,
                    Decimal(index % 97) / 10,
                    timedelta(),
                )
                quotes = QuoteChunks(root / "chunks", witness.chunks)
                ledger = tick_backtest(
                    (signal,),
                    quotes,
                    scenario=scenario,
                    account=account,
                    pip_size=Decimal("0.01"),
                    entry_atr_ticks={signal.breakout_id: Decimal(100 + index % 43)},
                    atr_reward_multiple=Decimal(2),
                    rollovers=(),
                    fixed_policy="OWNER_CANDIDATE",
                )
                settled += sum(trade.net_cash is not None for trade in ledger)
                previous["sha256"] = hashlib.sha256(
                    bytes.fromhex(previous["sha256"]) + wire.dump_json(ledger)
                ).hexdigest()
                if (index + 1) % 1000 == 0:
                    _replace(
                        checkpoint,
                        json.dumps(
                            {
                                "next": index + 1,
                                "sha256": previous["sha256"],
                            }
                        ).encode(),
                    )
            duration = perf_counter() - wall
            results.append(
                {
                    "resumed_at": previous["next"],
                    "through": boundary,
                    "seconds": duration,
                    "cpu_seconds": process_time() - cpu,
                    "trials_per_second": (boundary - previous["next"]) / duration,
                    "settled_portfolio_trades": settled,
                    "result_sha256": previous["sha256"],
                }
            )
    return {
        "provenance": "SYNTHETIC",
        "scope": "filesystem_read_hash_causal_tick_backtest_three_portfolios_costs_and_checkpoint",
        "tick_rows_per_trial": len(tick_rows),
        "stages": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, choices=(1000, 10000, 100000), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(benchmark(args.trials), indent=2) + "\n", encoding="utf-8")

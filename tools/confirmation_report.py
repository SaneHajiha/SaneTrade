"""Execution-plan sensitivity. Equal synthetic weighting is not an owner policy."""

import hashlib
import json
from collections import Counter
from decimal import Decimal
from itertools import product

from tools.negative_controls import latency

DELAYS = (0, 30, 120, 600)
WINDOWS = (30, 120, 600)
TAPE = ((0, 100), (30, 104), (60, 101), (120, 95), (150, 160), (600, 103), (660, 50), (720, 171))


def report(weights=(1, 1, 1, 1)):
    if len(weights) != 4 or any(type(v) is not int or v < 0 for v in weights) or not sum(weights):
        raise ValueError("Expected nonnegative integer weights with positive mass")
    rows = list(latency(delays=DELAYS, windows=WINDOWS, path=TAPE))
    cells = []
    for delay, ttl, portfolio in product(DELAYS, WINDOWS, ("FIXED", "ATR")):
        selected = [
            r for r in rows if (r["delay"], r["window"], r["portfolio"]) == (delay, ttl, portfolio)
        ]
        settled = [r["net_r"] for r in selected if r["net_r"] is not None]
        cells.append(
            dict(
                delay_s=delay,
                ttl_s=ttl,
                portfolio=portfolio,
                attempts=len(selected),
                outcomes=Counter(r["outcome"] for r in selected),
                settled=len(settled),
                conditional_net_r=sum(settled) / len(settled) if settled else None,
            )
        )
    expired = {}
    for ttl in WINDOWS:
        group = [r for r in rows if r["window"] == ttl]
        mass = {d: w for d, w in zip(DELAYS, weights, strict=True)}
        expired[ttl] = Decimal(
            sum(mass[r["delay"]] for r in group if r["outcome"] == "ENTRY_EXPIRED")
        ) / sum(mass[r["delay"]] for r in group)
    return dict(
        provenance="SYNTHETIC",
        delays_s=DELAYS,
        weights=weights,
        weighted_expiry=expired,
        rows=len(rows),
        cells=cells,
        price_path=TAPE,
        detail=rows,
        sha256=hashlib.sha256(json.dumps(rows, default=str, sort_keys=True).encode()).hexdigest(),
    )


if __name__ == "__main__":
    print(json.dumps(report(), default=str))

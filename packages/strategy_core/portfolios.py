"""Fixed and ATR research books with an explicit netting shadow policy."""

import math
from dataclasses import dataclass
from decimal import Decimal
from statistics import correlation
from typing import Literal

from packages.strategy_core.backtest import ReplayTrade

type Book = Literal["FIXED", "ATR"]


@dataclass(frozen=True)
class PortfolioReport:
    portfolio: Book
    status: Literal["RESEARCH", "SHADOW"]
    signal_count: int
    resolved_count: int
    total_resolved_r: Decimal


@dataclass(frozen=True)
class PortfolioComparison:
    fixed: PortfolioReport
    atr: PortfolioReport
    paired_signals: int
    paired_outcome_correlation: float | None


def compare(
    results: tuple[ReplayTrade, ...], *, mode: Literal["netting", "hedging"], primary: Book
) -> PortfolioComparison:
    if mode not in ("netting", "hedging") or primary not in ("FIXED", "ATR"):
        raise ValueError("Choose explicit account research mode and primary portfolio")
    fixed: dict[str, ReplayTrade] = {}
    atr: dict[str, ReplayTrade] = {}
    for item in results:
        book = fixed if item.portfolio == "FIXED" else atr
        if item.breakout_id in book:
            raise ValueError("Duplicate signal outcome in one portfolio")
        book[item.breakout_id] = item

    def summary(name: Book, entries: dict[str, ReplayTrade]) -> PortfolioReport:
        values = [item.net_r for item in entries.values() if item.net_r is not None]
        status: Literal["RESEARCH", "SHADOW"] = (
            "SHADOW" if mode == "netting" and name != primary else "RESEARCH"
        )
        return PortfolioReport(name, status, len(entries), len(values), sum(values, Decimal(0)))

    paired = []
    for key in sorted(fixed.keys() & atr.keys()):
        x, y = fixed[key].net_r, atr[key].net_r
        if x is not None and y is not None:
            paired.append((float(x), float(y)))
    measured = None
    if len(paired) >= 2:
        left, right = zip(*paired, strict=True)
        if all(math.isfinite(value) for pair in paired for value in pair) and (
            min(left) != max(left) and min(right) != max(right)
        ):
            measured = correlation(left, right)
    return PortfolioComparison(summary("FIXED", fixed), summary("ATR", atr), len(paired), measured)

"""Private market context derived from immutable native H4 snapshots."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from packages.strategy_core.atr import ClosedRange, atr_series
from services.api.archive_scanner import ArchiveScanner, scanner
from services.api.data_center import archive_inventory
from services.api.history_replay import collect
from services.api.owner_chart import PERIODS


class MarketSnapshot(BaseModel):
    source: Literal["XCHIEF_NATIVE_H4"] = "XCHIEF_NATIVE_H4"
    time_basis: Literal["UNVERIFIED_DST"] = "UNVERIFIED_DST"
    last_bar_label_s: int | None = None
    close_usd: Decimal | None = None
    atr14_sma_usd: Decimal | None = None
    consecutive_bars: int = 0
    structure: ArchiveScanner = Field(default_factory=ArchiveScanner)


def market_snapshot(root: Path) -> MarketSnapshot:
    dates = archive_inventory(None, root).native_h4_dates
    if not dates:
        return MarketSnapshot()
    earliest = dates[0] - timedelta(days=min(6, dates[0].toordinal() - 1))
    bars, *_ = collect(root, "xchief-h4-native", earliest, (dates[0] - earliest).days + 1)
    if not bars:
        return MarketSnapshot()
    # ATR never uses a previous close across an unexplained gap in the broker's labels.
    tail = bars[-1:]
    for bar in reversed(bars[:-1]):
        if tail[-1].time - bar.time != PERIODS["H4"] or len(tail) == 15:
            break
        tail.append(bar)
    latest = bars[-1]
    atr = atr_series(
        ClosedRange(Decimal(str(bar.high)), Decimal(str(bar.low)), Decimal(str(bar.close)))
        for bar in reversed(tail)
    )[-1]
    return MarketSnapshot(
        last_bar_label_s=latest.time,
        close_usd=Decimal(str(latest.close)),
        atr14_sma_usd=atr,
        consecutive_bars=len(tail),
        structure=scanner(bars),
    )

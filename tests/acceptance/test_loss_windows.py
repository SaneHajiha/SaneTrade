from datetime import UTC, date, datetime
from decimal import Decimal

from packages.strategy_core.loss_windows import Equity, TradingDay, losses


def t(day: int, hour: int = 0) -> datetime:
    return datetime(2026, 3, day, hour, tzinfo=UTC)


def test_synthetic_broker_day_reset_spans_dst_weekend_and_late_open() -> None:
    sessions = (
        TradingDay(date(2026, 3, 6), t(5, 22), t(6, 22), False),
        TradingDay(date(2026, 3, 10), t(9, 21), t(10, 21), True),
        TradingDay(date(2026, 3, 11), t(10, 21), t(11, 21), False),
    )
    equity = (Equity(t(9, 21), Decimal(1000)), Equity(t(10, 21), Decimal(990)))
    args = {"opening_equity": equity, "venue_sessions": sessions}
    assert (
        losses(current=Equity(t(8), Decimal(985)), provenance="SYNTHETIC", **args).reason
        == "CLOSED_SESSION"
    )
    mark = Equity(t(11, 2), Decimal(970))
    result = losses(current=mark, provenance="SYNTHETIC", **args)
    assert result.weekly == Decimal(".03") and result.daily == Decimal(20) / 990
    assert losses(current=mark, provenance="UNVERIFIED_DST", **args).daily is None
    assert (
        losses(current=mark, opening_equity=equity, provenance="SYNTHETIC").reason
        == "MISSING_OPEN_EQUITY"
    )


def test_utc_week_and_partial_broker_week_are_kept_separate() -> None:
    mark = Equity(t(11, 2), Decimal(980))
    openings = (Equity(t(9), Decimal(1000)), Equity(t(11), Decimal(990)))
    utc = losses(current=mark, opening_equity=openings, provenance="SYNTHETIC")
    assert utc.weekly == Decimal(".02") and utc.daily == Decimal(10) / 990
    only_wednesday = TradingDay(date(2026, 3, 11), t(11), t(11, 21), False)
    broker = losses(
        current=mark,
        opening_equity=openings,
        provenance="SYNTHETIC",
        venue_sessions=(only_wednesday,),
    )
    assert broker.daily == utc.daily and broker.weekly is None

"""Sanitized aggregate capture state for the private Preview panel."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    windows_minus_core_ms: tuple[int, int] | None = None
    observation_lane: Literal["recent", "contiguous"] | None = None
    capture_started_utc: AwareDatetime | None = None
    terminal_quote_label_ms: int | None = Field(default=None, ge=0)
    replicated_batches: int = Field(ge=0)
    observed_rows_with_overlap: int = Field(ge=0)
    unverified_windows: int = Field(ge=0)
    last_tick_server_msc: int | None
    last_tick_batch_receipt_utc: datetime | None
    dst: Literal["UNVERIFIED_DST"]
    transfer_utc: datetime | None
    capture_utc: datetime | None
    capture_state: Literal["CONNECTED", "DISCONNECTED", "PERMISSION_BLOCKED", "UNKNOWN"]
    windows_free_bytes: int | None = Field(ge=0)
    core_free_bytes: int = Field(ge=0)


class MarketWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: Literal["XAUUSD.p"]
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    start: AwareDatetime
    end: AwareDatetime
    status: Literal["OPEN", "CLOSED"]
    basis: Literal["XCHIEF_EXPLICIT_UTC"]


def market_window(path: Path, current: datetime) -> Literal["OPEN", "CLOSED", "UNKNOWN"]:
    # Optional operator-controlled UTC witness, never inferred from silence or server DST.
    try:
        with path.with_suffix(".session.json").open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) <= 4096:
            item = MarketWindow.model_validate_json(raw)
            if (
                item.start <= current < item.end
                and item.end - item.start <= timedelta(days=7)
                and item.start.utcoffset() == item.end.utcoffset() == timedelta()
            ):
                return item.status
    except (OSError, ValueError):
        pass
    return "UNKNOWN"


type TickPrice = Annotated[int, Field(gt=0, lt=100000000, strict=True)]
type BidBar = tuple[int, TickPrice, TickPrice, TickPrice, TickPrice]


class QuoteView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lane: Literal["recent", "contiguous"]
    label_ms: int = Field(ge=946684800000, lt=4102444800000)
    receipt_utc: AwareDatetime
    bid_ticks: TickPrice
    ask_ticks: TickPrice
    bars: list[BidBar] = Field(min_length=1, max_length=288)

    @model_validator(mode="after")
    def consistent(self) -> "QuoteView":
        previous = 0
        for t, o, h, low, c in self.bars:
            if (
                t <= previous
                or t % 300000
                or t // 86400000 != self.label_ms // 86400000
                or not low <= min(o, c) <= max(o, c) <= h
            ):
                raise ValueError("Invalid observed candle")
            previous = t
        if (
            previous != self.label_ms // 300000 * 300000
            or self.bars[-1][-1] != self.bid_ticks
            or self.ask_ticks < self.bid_ticks
            or self.receipt_utc.utcoffset() != timedelta()
        ):
            raise ValueError("Invalid observed quote")
        return self


def _quote(path: Path) -> QuoteView | None:
    try:
        with path.with_suffix(".quote.json").open("rb") as stream:
            raw = stream.read(32769)
        if len(raw) <= 32768:
            return QuoteView.model_validate_json(raw)
    except (OSError, ValidationError):
        pass
    return None


class CaptureStatus(BaseModel):
    quote: QuoteView | None = None
    recent_quote: bool = False
    market: Literal["OPEN", "CLOSED", "UNKNOWN"] = "UNKNOWN"
    tick_flow: Literal["RECENT_BATCH", "QUIET", "EXPECTED_PAUSE", "UNKNOWN"] = "UNKNOWN"
    status: Literal["unavailable", "stale", "degraded", "active"]
    reasons: tuple[str, ...] = ()
    observation: Observation | None = None


def read_capture_status(path: Path | None, now: datetime | None = None) -> CaptureStatus:
    if path is None:
        return CaptureStatus(status="unavailable")
    try:
        with path.open("rb") as stream:
            data = stream.read(8193)
        if len(data) > 8192:
            return CaptureStatus(status="unavailable", reasons=("invalid_projection",))
        observed = Observation.model_validate_json(data)
    except (OSError, ValidationError):
        return CaptureStatus(status="unavailable", reasons=("projection_unavailable",))
    try:
        with path.with_suffix(".detail.json").open("rb") as stream:
            detail = Observation.model_validate_json(stream.read(8193))
        if all(getattr(observed, k) == getattr(detail, k) for k in observed.model_fields_set):
            observed = detail
    except (OSError, ValidationError):
        pass
    current = now or datetime.now(UTC)
    reasons = []
    for label, stamp, threshold in (
        ("transfer_stale", observed.transfer_utc, 180),
        ("capture_stale", observed.capture_utc, 90),
    ):
        if (
            stamp is None
            or stamp.tzinfo is None
            or not timedelta(seconds=-5) <= current - stamp <= timedelta(seconds=threshold)
        ):
            reasons.append(label)
    if observed.capture_state != "CONNECTED":
        reasons.append(observed.capture_state.lower())
    if min(observed.windows_free_bytes or 0, observed.core_free_bytes) < 3 * 1024**3:
        reasons.append("disk_headroom_low")
    market = market_window(path, current)
    quote = _quote(path)
    if "transfer_stale" in reasons or "capture_stale" in reasons:
        return CaptureStatus(
            market=market, quote=quote, status="stale", reasons=tuple(reasons), observation=observed
        )
    flow: Literal["RECENT_BATCH", "QUIET", "EXPECTED_PAUSE", "UNKNOWN"] = "UNKNOWN"
    receipt = observed.last_tick_batch_receipt_utc
    if observed.capture_state == "CONNECTED":
        if market == "CLOSED":
            # A recently received archive batch can coexist with a documented closure.
            flow = "EXPECTED_PAUSE"
        elif receipt and receipt.tzinfo and -5 <= (current - receipt).total_seconds() <= 180:
            # Gross calendar separation only. Never assign a UTC offset to broker labels.
            broker_label = observed.last_tick_server_msc
            if broker_label is None:
                reasons.append("tick_label_missing")
            elif abs(int(receipt.timestamp() * 1000) - broker_label) > 36 * 3600 * 1000:
                reasons.append("tick_label_divergence")
            else:
                flow = "RECENT_BATCH"
        elif market == "OPEN":
            flow = "QUIET"
            reasons.append("open_market_quiet")
    # A heartbeat or a recent archive receipt alone cannot establish quote freshness.
    fresh = (
        quote is not None
        and not reasons
        and flow == "RECENT_BATCH"
        and quote.receipt_utc == receipt
        and quote.label_ms == observed.last_tick_server_msc
        and observed.terminal_quote_label_ms is not None
        and 0 <= observed.terminal_quote_label_ms - quote.label_ms <= 30000
        and timedelta() <= current - quote.receipt_utc <= timedelta(seconds=90)
        and observed.capture_started_utc is not None
        and timedelta() <= quote.receipt_utc - observed.capture_started_utc <= timedelta(seconds=90)
    )
    return CaptureStatus(
        quote=quote,
        recent_quote=fresh,
        market=market,
        tick_flow=flow,
        status="degraded" if reasons else "active",
        reasons=tuple(reasons),
        observation=observed,
    )

"""Sanitized aggregate capture state for the private Preview panel."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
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


class CaptureStatus(BaseModel):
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
    if "transfer_stale" in reasons or "capture_stale" in reasons:
        return CaptureStatus(status="stale", reasons=tuple(reasons), observation=observed)
    return CaptureStatus(
        status="degraded" if reasons else "active", reasons=tuple(reasons), observation=observed
    )

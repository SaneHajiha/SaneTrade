"""Read approved, immutable candle snapshots from a dedicated Core directory."""

import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Frame = Literal["M1", "M15", "H1", "H4"]
type Dataset = Literal["reviewed", "xchief-h4-native", "xchief-m1-derived"]
PERIODS: dict[Frame, int] = {"M1": 60, "M15": 900, "H1": 3600, "H4": 14400}
RESEARCH = {
    "xchief-h4-native": ("H4", "XCHIEF_NATIVE_H4"),
    "xchief-m1-derived": ("M1", "XCHIEF_DERIVED_M1"),
}


class Candle(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    time: int
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Invalid candle bounds")
        return self


class ChartSnapshot(BaseModel):
    source_sha256: str
    timeframe: Frame
    dataset: Dataset = "reviewed"
    time_basis: Literal["EXPLICIT_UTC", "UNVERIFIED_DST"] = "EXPLICIT_UTC"
    input_sha256: list[str] = Field(default_factory=list)
    quality: str | None = None
    candles: list[Candle]


def chart(root: Path, period: Frame, day: date, dataset: Dataset = "reviewed") -> ChartSnapshot:
    directory = (root / "XAUUSD.p" / period / day.isoformat()).resolve()
    if not directory.is_relative_to(root.resolve()) or not directory.is_dir():
        raise FileNotFoundError
    candidates = sorted(directory.glob("*.json"))
    if len(candidates) != 1:
        raise ValueError("Expected one reviewed snapshot for this date")
    file = candidates[0]
    if file.is_symlink() or file.stat().st_size > 512_000:
        raise ValueError("Invalid snapshot file")
    with file.open("rb") as stream:
        raw = stream.read(512_001)
    sha = hashlib.sha256(raw).hexdigest()
    if len(raw) > 512_000 or sha != file.stem:
        raise ValueError("Invalid snapshot identity")
    envelope = json.loads(raw)
    time_basis = "EXPLICIT_UTC"
    provenance = "XCHIEF_REVIEWED"
    if dataset != "reviewed":
        research_frame, provenance = RESEARCH[dataset]
        if period != research_frame:
            raise FileNotFoundError
        time_basis = "UNVERIFIED_DST"
    if not isinstance(envelope, dict) or (
        envelope.get("provenance"),
        envelope.get("symbol"),
        envelope.get("time_basis"),
    ) != (provenance, "XAUUSD.p", time_basis):
        raise ValueError("Snapshot provenance or time basis does not match the dataset")
    inputs: list[str] = []
    quality = None
    if dataset != "reviewed":
        supplied = envelope.get("input_sha256")
        quality = envelope.get("quality")
        if (
            not isinstance(supplied, list)
            or not 1 <= len(supplied) <= 4
            or any(
                not isinstance(item, str)
                or len(item) != 64
                or any(digit not in "0123456789abcdef" for digit in item)
                for item in supplied
            )
            or not isinstance(quality, str)
            or quality
            not in (
                {"H4_CLOSE_AND_VOLUME_MISMATCH", "H4_PRICE_MATCH_M1_UNVERIFIED"}
                if dataset == "xchief-m1-derived"
                else {"BROKER_H4_UNVERIFIED_DST"}
            )
        ):
            raise ValueError("Research snapshot requires source hashes and quality status")
        inputs = supplied
    result = ChartSnapshot.model_validate(
        {
            "source_sha256": sha,
            "timeframe": period,
            "dataset": dataset,
            "time_basis": time_basis,
            "input_sha256": inputs,
            "quality": quality,
            "candles": envelope.get("candles"),
        }
    )
    start = int(datetime.combine(day, time(), UTC).timestamp())
    end = start + int(timedelta(days=1).total_seconds())
    stamps = [item.time for item in result.candles]
    if (
        not stamps
        or stamps != sorted(set(stamps))
        or any(not start <= stamp < end or stamp % PERIODS[period] for stamp in stamps)
    ):
        raise ValueError("Invalid snapshot session or timestamps")
    return result

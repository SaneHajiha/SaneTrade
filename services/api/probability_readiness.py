"""Probability presentation contract with explicit readiness and interval semantics."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class NoProbability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Literal["L0"] = "L0"
    reason: Literal["INSUFFICIENT_VALIDATED_DATA", "OUT_OF_DISTRIBUTION", "MODEL_UNAVAILABLE"]
    probability: None = None


class EvidenceInterval(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    probability: float = Field(ge=0, le=1)
    lower: float = Field(ge=0, le=1)
    upper: float = Field(ge=0, le=1)
    sample_size: int = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if not self.lower <= self.probability <= self.upper:
            raise ValueError("Estimate must lie within its reported interval")
        return self


class HistoricalFrequency(EvidenceInterval):
    level: Literal["L1"]
    provenance: Literal["SYNTHETIC", "VERIFIED_REAL"]


class ModelProbability(EvidenceInterval):
    level: Literal["L2"]
    provenance: Literal["SYNTHETIC", "VERIFIED_REAL"]
    model_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    calibration_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


type ProbabilityReadiness = Annotated[
    NoProbability | HistoricalFrequency | ModelProbability, Field(discriminator="level")
]

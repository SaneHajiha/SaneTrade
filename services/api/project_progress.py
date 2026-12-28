"""Private acceptance dashboard backed by an operator-reviewed registry snapshot."""

from pathlib import Path
from typing import Literal, Self

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from services.api.settings import Settings

router = APIRouter(prefix="/v1/project", tags=["project"])
MAX_REGISTRY_BYTES = 524_288
type ProgressState = Literal[
    "PASS",
    "READY_NOW",
    "IN_PROGRESS",
    "READY_FOR_VALIDATION",
    "READY_FOR_RELEASE",
    "WAIT_EXTERNAL_DATA",
    "WAIT_REAL_TIME",
    "WAIT_OWNER",
    "BLOCKED_DEPENDENCY",
]


class ProjectTask(BaseModel):
    id: str = Field(pattern=r"^(CX|SMS)-[0-9]{3}$")
    title: str = Field(min_length=1, max_length=400)
    state: ProgressState
    gate: str | None = Field(default=None, max_length=20)
    evidence_level: str = Field(max_length=32)
    acceptance: str = Field(max_length=700)
    next_action: str = Field(max_length=1000)
    depends_on: list[str] = Field(max_length=30)


class ProjectCriterion(BaseModel):
    id: str = Field(pattern=r"^A[0-9]{2}$")
    title: str = Field(min_length=1, max_length=500)
    evidence_level: str = Field(max_length=32)
    evidence: str = Field(max_length=1000)


class ProjectMeasure(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    confirmed: int = Field(ge=0)
    total: int = Field(ge=1)
    basis: str = Field(min_length=1, max_length=700)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.confirmed > self.total:
            raise ValueError("Invalid project measure")
        return self


class ProjectDecision(BaseModel):
    id: str = Field(max_length=30)
    title: str = Field(min_length=1, max_length=150)
    example: str = Field(min_length=1, max_length=500)
    recommendation: str = Field(min_length=1, max_length=500)
    options: list[str] = Field(min_length=2, max_length=8)
    affects: list[str] = Field(max_length=15)
    recorded_at: AwareDatetime


class ProjectProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    as_of_utc: AwareDatetime
    tasks: list[ProjectTask] = Field(min_length=123, max_length=123)
    criteria: list[ProjectCriterion] = Field(min_length=59, max_length=59)
    sms_tasks: list[ProjectTask] = Field(max_length=30)
    measures: list[ProjectMeasure] = Field(max_length=20)
    decisions: list[ProjectDecision] = Field(max_length=40)

    @model_validator(mode="after")
    def keep_namespaces_separate(self) -> Self:
        primary = {item.id for item in self.tasks}
        sms = {item.id for item in self.sms_tasks}
        if (
            len(primary) != 123
            or any(not item.startswith("CX-") for item in primary)
            or len(sms) != len(self.sms_tasks)
            or any(not item.startswith("SMS-") for item in sms)
            or {item.id for item in self.criteria} != {f"A{n:02}" for n in range(1, 60)}
        ):
            raise ValueError("Invalid project registry IDs")
        return self


def read_registry(path: Path | None) -> ProjectProgress:
    if path is None or path.is_symlink() or not path.is_file():
        raise ValueError("Missing project registry")
    with path.open("rb") as stream:
        raw = stream.read(MAX_REGISTRY_BYTES + 1)
    if len(raw) > MAX_REGISTRY_BYTES:
        raise ValueError("Project registry exceeds size limit")
    return ProjectProgress.model_validate_json(raw)


@router.get("/progress", response_model=ProjectProgress)
def project_progress(request: Request, response: Response) -> ProjectProgress:
    headers = {"Cache-Control": "no-store"}
    if getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "forbidden", headers=headers)
    settings: Settings = request.app.state.settings
    try:
        result = read_registry(settings.project_progress_file)
    except (OSError, ValidationError, ValueError):
        raise HTTPException(503, "project_registry_unavailable", headers=headers) from None
    response.headers.update(headers)
    return result

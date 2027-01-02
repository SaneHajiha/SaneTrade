"""Authenticated research drafts and resumable synthetic workbench."""

import csv
import hashlib
import io
import json
import subprocess
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Literal, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from packages.strategy_core.backtest import ReplayTrade
from packages.strategy_core.research_rules import (
    ClosedObservation,
    ResearchRules,
    RuleEvaluation,
    RuleTape,
    RuleTapeResult,
    evaluate_rules,
    replay_rules,
)
from packages.strategy_core.rule_experiment import RuleExperiment, RuleReport, run_experiment
from packages.strategy_core.synthetic_workspace import simulate
from services.api import historical_grid, optuna_pilot, paper, research_jobs
from services.api.archive_short_scan import (
    ArchiveShortReport,
    ArchiveShortRequest,
    archive_short_scan,
)
from services.api.audit import append_event
from services.api.auth import Auth
from services.api.baseline_library import BaselineLibrary, library_result
from services.api.historical_study import (
    HistoricalCoverage,
    HistoricalReport,
    HistoricalStudy,
    historical_coverage,
    historical_study,
)
from services.api.history_replay import HistoryReport, HistoryRequest, history
from services.api.managed_auth import Permission
from services.api.market_snapshot import MarketSnapshot, market_snapshot
from services.api.owner_chart import ChartSnapshot, Dataset, Frame, chart
from services.api.owner_fixtures import OwnerFixture, ReviewedFixture, list_fixtures, save_fixture
from services.api.owner_study import OwnerStudy, OwnerStudyReport, execute_owner_study
from services.api.report_html import printable_report
from services.api.report_xlsx import SPEC, Cell, Sheet, workbook
from services.api.settings import Settings
from services.api.studio import StructurePreview, preview_structure
from services.api.web_workshop import (
    FILES as WORKSHOP_FILES,
)
from services.api.web_workshop import (
    DraftConflict,
    WorkshopDraft,
    managed_cuts,
    read_draft,
    save_draft,
    web_workshop,
)
from services.api.workspace_advisory import (
    CouncilRequest,
    CouncilResult,
    ModelCard,
    cards,
    council_history,
    run_council,
)
from services.api.workspace_signals import (
    SignalConflict,
    SignalDocument,
    SignalRecord,
    publish,
    signals_as_of,
)

router = APIRouter(prefix="/v1/workspace")
WRITERS = {"owner", "researcher"}
READERS = WRITERS | {"viewer", "operator"}
type Mode = Literal["replay", "grid"]
type Sampler = Literal[
    "sequential",
    "optuna_grid",
    "optuna_rules",
    "owner_replay",
    "historical_research",
    "optuna_history",
]
MODE_READ: dict[Mode, Permission] = {"replay": "backtest", "grid": "optimization"}
MODE_EXECUTE: dict[Mode, Permission] = {
    "replay": "backtest_execute",
    "grid": "optimization_execute",
}


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9‌ ؀-ۿ_-]+$")
    spread_ticks: int = Field(ge=0, le=6)
    fee_minor: int = Field(ge=0, le=10)
    atr_ticks: int = Field(ge=2, le=8)
    parent_id: UUID | None = None
    change_reason: str | None = Field(default=None, max_length=500)
    rules: ResearchRules | None = None


class Version(Draft):
    id: UUID
    created_at: datetime
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"


class RestoreDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current: UUID
    reason: str = Field(min_length=1, max_length=400)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    strategy_id: UUID
    mode: Literal["replay", "grid"]
    sampler: Sampler = "sequential"
    experiment: RuleExperiment | None = None
    owner_study: OwnerStudy | None = None
    historical_study: HistoricalStudy | None = None
    seed: int = Field(ge=0, le=2**31 - 1)
    candidates: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def replay_size(self) -> "RunRequest":
        if self.sampler == "owner_replay":
            if self.mode != "replay" or self.candidates != 1 or self.owner_study is None:
                raise ValueError("The owner study is one explicitly configured replay")
        elif self.owner_study is not None:
            raise ValueError("Unexpected owner study parameters")
        if self.sampler == "historical_research":
            if self.mode != "replay" or self.candidates != 1 or self.historical_study is None:
                raise ValueError("Historical research requires explicit replay parameters")
        elif self.sampler == "optuna_history":
            study = self.historical_study
            if (
                self.mode != "grid"
                or self.candidates != 4
                or not study
                or study.start != study.end
                or study.spread_basis != "OBSERVED"
                or study.spread_ticks != 0
                or study.commission_basis != "SCENARIO"
                or study.fixed_semantics != "ABSOLUTE_PRICE_V1"
            ):
                raise ValueError("Require one observed day, price units and scenario commission")
        elif self.historical_study is not None:
            raise ValueError("Unexpected historical study parameters")
        if self.sampler == "optuna_rules":
            if self.mode != "grid" or self.candidates != 20 or self.experiment is None:
                raise ValueError("Rule trials require an explicit tape and full grid")
            tape = self.experiment.tape
            if (
                len(tape.bars) > 128
                or tape.bars[0].provenance != "SYNTHETIC"
                or tape.through != tape.bars[-1].available_at
            ):
                raise ValueError("Bounded synthetic replay required")
        elif self.experiment is not None:
            raise ValueError("Unexpected tape")
        if self.sampler == "optuna_grid" and (self.mode != "grid" or self.candidates > 100):
            raise ValueError("Bounded Optuna pilot requires 1..100 grid candidates")
        if self.mode == "replay" and self.candidates != 1:
            raise ValueError("A replay has exactly one candidate")
        return self


class PortfolioMetrics(BaseModel):
    reason: str
    net_cash: Decimal | None
    total_cost_cash: Decimal | None
    mfe_ticks: Decimal | None
    mae_ticks: Decimal | None

    @classmethod
    def from_trade(cls, trade: ReplayTrade) -> "PortfolioMetrics":
        return cls.model_validate(trade, from_attributes=True)


class Score(BaseModel):
    candidate: int
    fixed_net_r: Decimal | None
    atr_net_r: Decimal | None
    fixed: PortfolioMetrics | None = None
    atr: PortfolioMetrics | None = None


class CandidatePoint(BaseModel):
    index: int = Field(ge=0, le=999)
    fixed_net_r: Decimal | None
    atr_net_r: Decimal | None


class Landscape(BaseModel):
    expected: int
    points: list[CandidatePoint]
    pareto_indices: list[int]
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"


class Run(BaseModel):
    id: UUID
    strategy_id: UUID
    mode: Literal["replay", "grid"]
    sampler: Sampler = "sequential"
    owner_study: OwnerStudy | None = None
    historical_study: HistoricalStudy | None = None
    grid_rows: list[historical_grid.GridRow] | None = None
    grid_fronts: dict[str, list[int]] | None = None
    failure_reason: str | None = None
    status: Literal["queued", "running", "cancelled", "failed", "done"]
    seed: int
    position: int
    candidates: int
    best: Score | None
    provenance: Literal["SYNTHETIC", "RESEARCH_UNVERIFIED"] = "SYNTHETIC"


class PilotAvailability(BaseModel):
    grid: bool
    rules: bool
    worker_only: bool = False


class AuditRow(BaseModel):
    index: int
    action: str
    occurred_at: datetime


def _member(request: Request) -> tuple[str, str, frozenset[Permission]] | None:
    return cast(
        "tuple[str, str, frozenset[Permission]] | None",
        getattr(request.state, "managed_principal", None),
    )


def _owner(request: Request) -> str | None:
    principal = _member(request)
    return principal[0] if principal is not None else None


def _require_archive_owner(request: Request) -> None:
    if _member(request) is not None or getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "workspace_forbidden")


def _require_historical_research(request: Request) -> None:
    principal = _member(request)
    if (
        principal is not None
        and {"historical_research_execute", "backtest_execute"} <= principal[2]
    ):
        return
    _require_archive_owner(request)


def _engine(
    request: Request, allowed: set[str], permissions: set[Permission] | None = None
) -> Engine:
    principal = _member(request)
    permitted = (
        bool(principal[2] & (permissions or set()))
        if principal is not None
        else getattr(request.state, "verified_role", None) in allowed
    )
    if not permitted:
        raise HTTPException(403, "workspace_forbidden")
    database: Engine | None = request.app.state.engine
    if database is None:
        raise HTTPException(503, "database_unconfigured")
    return database


@router.get("/owner-workshop", response_class=FileResponse, include_in_schema=False)
def owner_workshop(request: Request) -> FileResponse:
    if getattr(request.state, "verified_role", None) != "owner" or _member(request):
        raise HTTPException(403, "workspace_forbidden")
    file: Path | None = request.app.state.settings.owner_workshop_file
    if file is None or not file.is_file() or file.is_symlink() or file.stat().st_size > 1_000_000:
        raise HTTPException(404, "owner_workshop_unavailable")
    return FileResponse(
        file,
        filename="SaneTrade-CX055.html",
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def _workshop_paths(request: Request) -> tuple[Path, Path]:
    _require_archive_owner(request)
    config: Settings = request.app.state.settings
    if config.owner_workshop_file is None or config.auth_counter_file is None:
        raise HTTPException(404, "owner_workshop_unavailable")
    state = config.auth_counter_file.with_name("cx055-owner-notes.sqlite3")
    return config.owner_workshop_file, state


WORKSHOP_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@router.get("/owner-workshop/review", response_class=HTMLResponse, include_in_schema=False)
def owner_workshop_review(request: Request) -> HTMLResponse:
    source, state = _workshop_paths(request)
    try:
        cuts = managed_cuts(source)
        document = web_workshop(cuts, read_draft(state, cuts))
    except (OSError, ValueError):
        raise HTTPException(404, "owner_workshop_unavailable") from None
    return HTMLResponse(document, headers=WORKSHOP_HEADERS)


@router.get("/owner-workshop/review.js", response_class=FileResponse, include_in_schema=False)
def owner_workshop_script(request: Request) -> FileResponse:
    _workshop_paths(request)
    return FileResponse(
        WORKSHOP_FILES / "blind_review_page.js",
        media_type="text/javascript",
        headers=WORKSHOP_HEADERS,
    )


@router.post("/owner-workshop/draft", include_in_schema=False)
def owner_workshop_save(request: Request, body: WorkshopDraft) -> dict[str, int]:
    source, state = _workshop_paths(request)
    try:
        return {"revision": save_draft(state, managed_cuts(source), body)}
    except DraftConflict:
        raise HTTPException(409, "owner_workshop_version_conflict") from None
    except (OSError, ValueError):
        raise HTTPException(422, "owner_workshop_draft_invalid") from None


@router.post("/archive-short-scan", response_model=ArchiveShortReport)
def owner_archive_scan(request: Request, body: ArchiveShortRequest) -> ArchiveShortReport:
    if getattr(request.state, "verified_role", None) != "owner" or _member(request):
        raise HTTPException(403, "workspace_forbidden")
    root: Path | None = request.app.state.settings.owner_research_chart_root
    if root is None:
        raise HTTPException(503, "research_chart_unconfigured")
    try:
        return archive_short_scan(root, body)
    except (OSError, ValueError) as exc:
        raise HTTPException(422, "research_history_invalid") from exc


@router.get("/strategies", response_model=list[Version])
def strategies(request: Request) -> list[Version]:
    with _engine(
        request, READERS, {"strategies", "strategy_write", *MODE_EXECUTE.values()}
    ).connect() as conn:
        rows = conn.execute(
            text("""
            SELECT id,parent_id,spec,created_at FROM workspace_scoped_strategies
            WHERE owner_login IS NOT DISTINCT FROM :owner
            ORDER BY created_at DESC,id LIMIT 100
        """),
            {"owner": _owner(request)},
        )
        return [
            Version(id=row.id, parent_id=row.parent_id, created_at=row.created_at, **row.spec)
            for row in rows
        ]


@router.post("/strategies", response_model=Version, status_code=201)
def create_strategy(request: Request, draft: Draft) -> Version:
    owner = _owner(request)
    with _engine(request, WRITERS, {"strategy_write"}).begin() as conn:
        if (
            draft.parent_id
            and conn.scalar(
                text(
                    "SELECT id FROM workspace_scoped_strategies WHERE id=:id "
                    "AND owner_login IS NOT DISTINCT FROM :owner"
                ),
                {"id": draft.parent_id, "owner": owner},
            )
            is None
        ):
            raise HTTPException(404, "parent_missing")
        return _insert_strategy(conn, draft, owner=owner)


def _insert_strategy(
    conn: Connection, draft: Draft, source: UUID | None = None, *, owner: str | None = None
) -> Version:
    key = uuid4()
    at = conn.execute(
        text(
            """
                INSERT INTO workspace_strategies (id,parent_id,spec)
                VALUES (:id,:parent,CAST(:spec AS jsonb)) RETURNING created_at
        """
            if owner is None
            else """
                INSERT INTO workspace_member_strategies (id,parent_id,spec,owner_login)
                VALUES (:id,:parent,CAST(:spec AS jsonb),:owner) RETURNING created_at
        """
        ),
        {
            "id": key,
            "parent": draft.parent_id,
            "owner": owner,
            "spec": draft.model_dump_json(exclude={"parent_id"}),
        },
    ).scalar_one()
    evidence: dict[str, object] = {"id": str(key)}
    if owner is not None:
        evidence["actor"] = owner
    if source is not None:
        evidence["source"] = str(source)
    append_event(
        conn, "workspace.strategy.restore" if source else "workspace.strategy.create", evidence
    )
    return Version(id=key, created_at=at, **draft.model_dump())


@router.post("/strategies/{source}/restore", response_model=Version, status_code=201)
def restore_strategy(request: Request, source: UUID, body: RestoreDraft) -> Version:
    owner = _owner(request)
    with _engine(request, WRITERS, {"strategy_write"}).begin() as conn:
        versions = dict(
            conn.execute(
                text(
                    "SELECT id,spec FROM workspace_scoped_strategies WHERE id IN (:current,:source)"
                    " AND owner_login IS NOT DISTINCT FROM :owner"
                ),
                {"current": body.current, "source": source, "owner": owner},
            )
            .tuples()
            .all()
        )
        if source == body.current:
            raise HTTPException(409, "identical_strategy_versions")
        if len(versions) != 2:
            raise HTTPException(404, "strategy_missing")
        draft = Draft.model_validate(
            {**versions[source], "parent_id": body.current, "change_reason": body.reason}
        )
        return _insert_strategy(conn, draft, source, owner=owner)


@router.post("/strategies/{key}/evaluate", response_model=RuleEvaluation)
def evaluate_strategy(
    request: Request, key: UUID, observation: ClosedObservation
) -> RuleEvaluation:
    return evaluate_rules(_read_rules(request, key), observation)


@router.post("/strategies/{key}/replay", response_model=RuleTapeResult)
def replay_strategy(request: Request, key: UUID, tape: RuleTape) -> RuleTapeResult:
    _engine(request, WRITERS, {"backtest_execute"})
    return replay_rules(_read_rules(request, key), tape)


@router.post("/strategies/{key}/studio", response_model=StructurePreview)
def studio_preview(request: Request, key: UUID, body: HistoricalStudy) -> StructurePreview:
    _require_historical_research(request)
    rules = _read_rules(request, key)
    root: Path | None = request.app.state.settings.owner_research_chart_root
    if root is None:
        raise HTTPException(503, "historical_archive_unavailable")
    try:
        return preview_structure(root, rules, body)
    except FileNotFoundError:
        raise HTTPException(404, "no_h4_data") from None
    except (ValueError, OSError):
        raise HTTPException(422, "unqualified_preview") from None


@router.post("/strategies/{key}/history", response_model=HistoryReport)
def strategy_history(request: Request, key: UUID, body: HistoryRequest) -> HistoryReport:
    if getattr(request.state, "verified_role", None) != "owner" or _owner(request) is not None:
        raise HTTPException(403, "workspace_forbidden")
    _engine(request, {"owner"}, {"backtest_execute"})
    settings: Settings = request.app.state.settings
    root = settings.owner_research_chart_root
    if not root:
        raise HTTPException(503, "research_chart_unconfigured")
    rules = _read_rules(request, key)
    try:
        return history(root, key, rules, body)
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        raise HTTPException(422, "research_history_invalid") from exc


@router.post("/strategies/{key}/experiment", response_model=RuleReport)
def strategy_experiment(request: Request, key: UUID, body: RuleExperiment) -> RuleReport:
    engine = _engine(request, WRITERS, {"backtest_execute"})
    rules = _read_rules(request, key)
    try:
        report = run_experiment(key, rules, body)
    except ValueError as exc:
        raise HTTPException(422, "invalid_rule_experiment") from exc
    try:
        with engine.begin() as conn:
            append_event(
                conn,
                "workspace.trial.manual",
                {
                    "strategy": str(key),
                    "fingerprint": report.fingerprint,
                    "researcher": _owner(request) or request.state.verified_role,
                    "engine": report.engine,
                    "provenance": report.provenance,
                },
            )
    except SQLAlchemyError:
        raise HTTPException(503, "workspace_db_unavailable") from None
    return report


def _read_rules(request: Request, key: UUID) -> ResearchRules:
    with _engine(
        request, READERS, {"strategies", "strategy_write", "backtest_execute"}
    ).connect() as conn:
        value = conn.scalar(
            text(
                "SELECT spec FROM workspace_scoped_strategies WHERE id=:id "
                "AND owner_login IS NOT DISTINCT FROM :owner"
            ),
            {"id": key, "owner": _owner(request)},
        )
    if value is None:
        raise HTTPException(404, "strategy_missing")
    rules = Draft.model_validate(value).rules
    if rules is None:
        raise HTTPException(409, "research_rules_missing")
    return rules


def _runs(
    conn: Connection,
    key: UUID | None = None,
    *,
    owner: str | None = None,
    modes: tuple[Mode, ...] = ("replay", "grid"),
) -> list[Run]:
    rows = conn.execute(
        text("""
            SELECT r.id,r.strategy_id,r.mode,r.candidates,j.status,j.seed,j.position,
              j.checkpoint->'best' AS best,
              j.checkpoint->'owner_study' AS owner_study,
              j.checkpoint->'historical_study' AS historical_study,
              j.checkpoint->'grid_rows' AS grid_rows, j.checkpoint->'grid_fronts' AS grid_fronts,
              CASE WHEN j.checkpoint->>'sampler' IN ('historical_research','optuna_history')
                THEN j.result->>'reason' END AS failure_reason,
              CASE WHEN j.checkpoint->>'sampler' IN ('historical_research','optuna_history')
                THEN 'RESEARCH_UNVERIFIED' ELSE 'SYNTHETIC' END AS provenance,
              COALESCE(j.checkpoint->>'sampler','sequential') AS sampler
            FROM workspace_scoped_runs r JOIN research_jobs j ON j.id=r.id
            WHERE (CAST(:id AS uuid) IS NULL OR r.id=:id)
              AND r.owner_login IS NOT DISTINCT FROM :owner AND r.mode=ANY(:modes)
            ORDER BY j.created_at DESC,r.id LIMIT 50
        """),
        {"id": key, "owner": owner, "modes": list(modes)},
    ).mappings()
    return [Run(**row) for row in rows]


def _find(conn: Connection, key: UUID, *, owner: str | None = None) -> Run:
    found = _runs(conn, key, owner=owner)
    if not found:
        raise HTTPException(404, "run_missing")
    return found[0]


def _front(points: list[CandidatePoint]) -> list[int]:
    # Sweep maximized axes. For an exact tie, keep the first candidate by index.
    by_score = sorted(
        (
            (p.fixed_net_r, p.atr_net_r, -p.index)
            for p in points
            if p.fixed_net_r is not None and p.atr_net_r is not None
        ),
        reverse=True,
    )
    highest: Decimal | None = None
    front = []
    for _, atr, reverse_index in by_score:
        if highest is None or atr > highest:
            front.append(-reverse_index)
            highest = atr
    return sorted(front)


@router.get("/runs/{key}/landscape", response_model=Landscape)
def landscape(request: Request, key: UUID) -> Landscape:
    owner = _owner(request)
    with _engine(request, READERS, {*MODE_READ.values(), *MODE_EXECUTE.values()}).connect() as conn:
        run = _find(conn, key, owner=owner)
        _engine(request, READERS, {MODE_READ[run.mode], MODE_EXECUTE[run.mode]})
        if run.mode != "grid" or run.sampler == "optuna_history":
            raise HTTPException(409, "landscape_requires_grid")
        series = conn.scalar(
            text("""
                SELECT j.checkpoint->'surface'
                FROM research_jobs j JOIN workspace_scoped_runs r ON r.id=j.id
                WHERE r.id=:key AND r.owner_login IS NOT DISTINCT FROM :owner
                """),
            {"key": key, "owner": owner},
        )
    points = TypeAdapter(list[CandidatePoint]).validate_python(series or [])
    return Landscape(expected=run.candidates, points=points, pareto_indices=_front(points))


@router.get("/runs", response_model=list[Run])
def runs(request: Request) -> list[Run]:
    principal = _member(request)
    modes = tuple(
        mode
        for mode in MODE_READ
        if principal is None or principal[2] & {MODE_READ[mode], MODE_EXECUTE[mode]}
    )
    with _engine(request, READERS, {*MODE_READ.values(), *MODE_EXECUTE.values()}).connect() as conn:
        items = _runs(conn, owner=_owner(request), modes=modes)
        can_grid = (
            {"optimization_execute", "historical_research_execute", "backtest_execute"}
            <= principal[2]
            if principal
            else getattr(request.state, "verified_role", None) == "owner"
        )
        return [r for r in items if r.sampler != "optuna_history" or can_grid]


def _pilot_enabled(request: Request) -> bool:
    settings: Settings = request.app.state.settings
    if settings.production_sessions:
        return settings.research_worker_only and settings.production_optuna_enabled
    return optuna_pilot.runtime() is not None


@router.get("/runs/pilot", response_model=PilotAvailability)
def pilot_availability(request: Request) -> PilotAvailability:
    _engine(request, READERS, {*MODE_READ.values(), *MODE_EXECUTE.values()})
    principal = _member(request)
    if principal is not None:
        grid = "optimization_execute" in principal[2]
        rules = grid and "backtest_execute" in principal[2]
    else:
        grid = rules = getattr(request.state, "verified_role", None) in WRITERS
    available = grid and _pilot_enabled(request)
    return PilotAvailability(
        grid=available,
        rules=available and rules,
        worker_only=request.app.state.settings.research_worker_only,
    )


def _owner_report(conn: Connection, key: UUID) -> OwnerStudyReport:
    report = conn.scalar(
        text("SELECT result->'owner_report' FROM research_jobs WHERE id=:key"), {"key": key}
    )
    if report is None:
        raise HTTPException(409, "run_result_unavailable")
    return OwnerStudyReport.model_validate(report)


@router.get("/runs/{key}/owner-report", response_model=OwnerStudyReport)
def owner_study_report(request: Request, key: UUID) -> OwnerStudyReport:
    with _engine(request, READERS, {"backtest", "backtest_execute"}).connect() as conn:
        run = _find(conn, key, owner=_owner(request))
        if run.status != "done" or run.sampler != "owner_replay":
            raise HTTPException(409, "run_result_unavailable")
        return _owner_report(conn, key)


def _historical_report(conn: Connection, key: UUID) -> HistoricalReport:
    report = conn.scalar(
        text("SELECT result->'historical_report' FROM research_jobs WHERE id=:key"), {"key": key}
    )
    if report is None:
        raise HTTPException(409, "run_result_unavailable")
    return HistoricalReport.model_validate(report)


@router.get("/runs/{key}/historical-report", response_model=HistoricalReport)
def historical_report(request: Request, key: UUID) -> HistoricalReport:
    _require_historical_research(request)
    with _engine(request, {"owner"}, {"backtest_execute"}).connect() as conn:
        run = _find(conn, key, owner=_owner(request))
        if run.status != "done" or run.sampler != "historical_research":
            raise HTTPException(409, "run_result_unavailable")
        return _historical_report(conn, key)


@router.get("/baseline-library", response_model=BaselineLibrary)
def baseline_library(request: Request) -> BaselineLibrary:
    _require_archive_owner(request)
    return library_result()


@router.get("/market-snapshot", response_model=MarketSnapshot)
def archive_market_snapshot(request: Request) -> MarketSnapshot:
    _require_archive_owner(request)
    root: Path | None = request.app.state.settings.owner_research_chart_root
    if root is None:
        raise HTTPException(503, "historical_archive_unavailable")
    try:
        return market_snapshot(root)
    except (OSError, ValueError):
        raise HTTPException(422, "historical_archive_invalid") from None


@router.get("/historical-coverage", response_model=HistoricalCoverage)
def archive_coverage(request: Request, start: date, end: date) -> HistoricalCoverage:
    _require_historical_research(request)
    root: Path | None = request.app.state.settings.owner_research_chart_root
    if root is None:
        raise HTTPException(503, "historical_archive_unavailable")
    if not date(2000, 1, 1) <= start <= end <= date(2090, 1, 1) or (end - start).days >= 366:
        raise HTTPException(422, "invalid_archive_range")
    coverage = historical_coverage(root, start, end)
    if _member(request) is not None:
        return coverage.model_copy(update={"dated_commission_available": False})
    return coverage


@router.get("/runs/{key}/report/{kind}", response_class=Response)
def run_report(
    request: Request, key: UUID, kind: Literal["json", "csv", "xlsx", "html"]
) -> Response:
    with _engine(request, READERS, {*MODE_READ.values(), *MODE_EXECUTE.values()}).connect() as conn:
        result = _find(conn, key, owner=_owner(request))
        _engine(request, READERS, {MODE_READ[result.mode], MODE_EXECUTE[result.mode]})
        if result.sampler == "owner_replay" and result.status == "done":
            return _owner_download(key, kind, _owner_report(conn, key))
        if result.sampler == "optuna_history":
            _require_historical_research(request)
            _engine(request, WRITERS, {"optimization_execute"})
            if kind != "json" or result.status != "done":
                raise HTTPException(409, "run_result_unavailable")
            return Response(
                result.model_dump_json(),
                media_type="application/json",
                headers={"Cache-Control": "no-store"},
            )
        if result.sampler == "historical_research":
            _require_historical_research(request)
            if result.status != "done":
                raise HTTPException(409, "run_result_unavailable")
            return _owner_download(key, kind, _historical_report(conn, key))
    if kind in {"xlsx", "html"}:
        raise HTTPException(409, "spreadsheet_requires_owner_study")
    if result.status != "done" or result.best is None:
        raise HTTPException(409, "run_result_unavailable")
    report = result.model_dump(mode="json")
    if result.sampler == "optuna_rules":
        report["objective"] = "SUM_SETTLED_R_REQUIRE_ALL_SETTLED"
        report["reward_atr"] = result.best.candidate
    report["aggregate_metrics_unavailable"] = [
        "win_rate",
        "profit_factor",
        "expectancy",
        "drawdown",
        "sharpe",
        "calmar",
    ]
    report["aggregate_metrics_reason"] = (
        "RULE_GRID_SUMMARY" if result.sampler == "optuna_rules" else "SINGLE_FIXTURE_PER_PORTFOLIO"
    )
    filename = f"sanetrade-research-{key}.{kind}"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    if kind == "json":
        return Response(
            json.dumps(report, ensure_ascii=False), media_type="application/json", headers=headers
        )
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["روش", "منشأ", "خالص R", "خالص حساب", "هزینه", "MFE", "MAE", "نتیجه"])
    for book, value, net in (
        ("Fixed", result.best.fixed, result.best.fixed_net_r),
        ("ATR", result.best.atr, result.best.atr_net_r),
    ):
        writer.writerow(
            [
                book,
                result.provenance,
                net,
                value.net_cash if value else None,
                value.total_cost_cash if value else None,
                value.mfe_ticks if value else None,
                value.mae_ticks if value else None,
                value.reason if value else None,
            ]
        )
    return Response("\ufeff" + stream.getvalue(), media_type="text/csv", headers=headers)


def _owner_download(
    key: UUID,
    kind: Literal["json", "csv", "xlsx", "html"],
    report: OwnerStudyReport | HistoricalReport,
) -> Response:
    headers = {
        "Content-Disposition": f'attachment; filename="sanetrade-research-{key}.{kind}"',
        "Cache-Control": "no-store",
    }
    if kind == "json":
        return Response(report.model_dump_json(), media_type="application/json", headers=headers)
    rows: list[list[Cell]] = [
        [
            "portfolio",
            "provenance",
            "opportunity",
            "outcome",
            "entry_utc",
            "exit_utc",
            "entry_ticks",
            "exit_ticks",
            "net_cash",
            "total_cost",
            "MFE",
            "MAE",
            "stop_ticks",
            "target_ticks",
            "rejection",
        ],
    ]
    if isinstance(report, HistoricalReport):
        rows[0].extend(
            [
                "metrics_version",
                "net_r_basis",
                "net_r_denominator_usd",
                "net_r",
                "entry_deviation_limit_ticks",
                "bos_distance_ticks",
                "gap_policy",
                "fixed_semantics",
                "atr_smoothing",
                "max_liquidation_drawdown_usd",
            ]
        )
    for row in report.portfolios:
        for trade in row.trades:
            rows.append(
                [
                    row.variant,
                    report.provenance,
                    trade.breakout_id,
                    trade.reason,
                    trade.entry_at,
                    trade.exit_at,
                    trade.fill_ticks,
                    trade.exit_ticks,
                    trade.net_cash,
                    trade.total_cost_cash,
                    trade.mfe_ticks,
                    trade.mae_ticks,
                    trade.stop_ticks,
                    trade.target_ticks,
                    trade.rejection,
                ]
            )
            if isinstance(report, HistoricalReport):
                rows[-1].extend(
                    [
                        report.metrics_version or "UNVERSIONED",
                        "INITIAL_STOP" if report.metrics_version else "ACCOUNT",
                        trade.initial_risk_cash
                        if report.metrics_version
                        else report.parameters.capital,
                        trade.net_r,
                        report.parameters.max_entry_ticks,
                        trade.geometry.bos_distance_ticks if trade.geometry else None,
                        report.parameters.gap_policy,
                        report.parameters.fixed_semantics,
                        report.parameters.smoothing,
                        row.max_liquidation_drawdown,
                    ]
                )
    if kind in {"xlsx", "html"}:
        summaries: list[list[Cell]] = [
            [
                "portfolio",
                "provenance",
                "costs",
                "settled",
                "gross_cash",
                "net_cash",
                "profit_factor",
                "realized_drawdown",
                "busy",
            ]
        ]
        summaries.extend(
            [
                row.variant,
                report.provenance,
                report.costs,
                row.settled,
                row.gross_pnl,
                row.net_profit,
                row.profit_factor,
                row.max_realized_drawdown,
                row.busy,
            ]
            for row in report.portfolios
        )
        sheets: list[Sheet] = [("Summary", summaries), ("Trades", rows)]
        if isinstance(report, HistoricalReport):
            sheets.extend(_historical_sheets(report))
        if kind == "html":
            explanation = "ورودی مصنوعی و هزینهٔ فرضی"
            if isinstance(report, HistoricalReport):
                sheets[2] = ("Provenance", [["field", "value"], *sheets[2][1]])
                explanation = (
                    "پژوهش ساختاری. شاهد اجرای مالی کامل نیست."
                    if report.execution == "STRUCTURAL_ONLY"
                    else "پژوهش مالی با Bid/Ask و هزینهٔ فرضی. اجرای حساب واقعی انجام نشده است."
                )
            headers["X-Content-Type-Options"] = "nosniff"
            return Response(
                printable_report(report.provenance, explanation, sheets),
                media_type="text/html",
                headers=headers,
            )
        return Response(
            workbook(sheets),
            media_type=f"{SPEC}.sheet",
            headers=headers,
        )
    stream = io.StringIO()
    if isinstance(report, HistoricalReport) and report.execution == "STRUCTURAL_ONLY":
        rows = _historical_sheets(report)[1][1]
    csv.writer(stream).writerows(rows)
    return Response("\ufeff" + stream.getvalue(), media_type="text/csv", headers=headers)


def _historical_sheets(report: HistoricalReport) -> list[tuple[str, list[list[Cell]]]]:
    metadata: list[list[Cell]] = [
        ["provenance", report.provenance],
        ["execution", report.execution],
        ["metrics_version", report.metrics_version or "UNVERSIONED"],
        ["net_r_basis", "INITIAL_STOP" if report.metrics_version else "ACCOUNT"],
        ["gap_policy", report.parameters.gap_policy],
        ["fixed_semantics", report.parameters.fixed_semantics],
        ["atr_smoothing", report.parameters.smoothing],
        ["max_bos_ticks", report.parameters.max_bos_ticks],
        [
            "execution_from_utc",
            report.execution_window.covered_from if report.execution_window else None,
        ],
        [
            "execution_through_utc",
            report.execution_window.covered_through if report.execution_window else None,
        ],
        ["execution_scope", report.execution_window.selection if report.execution_window else None],
        ["clock", report.clock],
        ["costs", report.costs],
        [
            "commission_document_sha256",
            report.commission_terms.document_sha256 if report.commission_terms else None,
        ],
        [
            "commission_entry_usd_per_lot",
            report.commission_terms.entry_usd_per_lot if report.commission_terms else None,
        ],
        [
            "commission_exit_usd_per_lot",
            report.commission_terms.exit_usd_per_lot if report.commission_terms else None,
        ],
        ["source_sha256", report.source_sha256],
        ["strategy_id", str(report.strategy_id)],
        ["strategy_rules", report.rules.model_dump_json()],
        ["h4_steps", report.h4_steps],
        ["h1_bars", report.h1_bars],
        ["m1_bars", report.m1_bars],
    ]
    metadata.extend([[metric, reason] for metric, reason in report.unavailable.items()])
    if report.diagnostics is not None:
        diagnostic = report.diagnostics
        metadata.extend(
            [
                ["warmup_h4", diagnostic.warmup_h4],
                ["minimum_warmup_h4", diagnostic.minimum_warmup_h4],
                ["entry_signals", diagnostic.entry_signals],
                ["evaluation_result", diagnostic.result],
            ]
        )
        for variant, counts in diagnostic.portfolio_outcomes.items():
            metadata.extend([[f"{variant}:{reason}", count] for reason, count in counts.items()])
    candidates: list[list[Cell]] = [
        ["provenance", "broker_label", "identity", "side", "decision", "close_ticks"],
    ]
    for candidate in report.candidates:
        candidates.append(
            [
                report.provenance,
                candidate.label_s,
                candidate.identity,
                candidate.side,
                candidate.status,
                candidate.close_ticks,
            ]
        )
    metrics: list[list[Cell]] = [
        [
            "portfolio",
            "win_rate",
            "expectancy",
            "realized_rr",
            "mfe_ticks",
            "mae_ticks",
            "longest_win_streak",
            "longest_loss_streak",
            "total_cost_cash",
            "initial_capital",
            "settled_balance",
            "best_trade",
            "worst_trade",
        ]
    ]
    balances: list[list[Cell]] = [["portfolio", "settled_at_utc", "balance_usd", "drawdown_usd"]]
    periods: list[list[Cell]] = [["portfolio", "period_type", "utc_period", "net_cash"]]
    for row in report.portfolios:
        metrics.append(
            [
                row.variant,
                row.win_rate,
                row.expectancy,
                row.realized_rr,
                row.mean_mfe_ticks,
                row.mean_mae_ticks,
                row.longest_winning_streak,
                row.longest_losing_streak,
                row.total_cost,
                row.initial_capital,
                row.settled_balance,
                row.best_trade,
                row.worst_trade,
            ]
        )
        balances.extend(
            [[row.variant, point.at, point.balance, point.drawdown] for point in row.balance]
        )
        for period_type, values in row.settled_periods.items():
            periods.extend(
                [[row.variant, period_type, key, value] for key, value in values.items()]
            )
    return [
        ("Provenance", metadata),
        ("Candidates", candidates),
        ("Research metrics", metrics),
        ("Settled balance", balances),
        ("Periods", periods),
    ]


def _rule_hash(key: UUID, seed: int, rules: ResearchRules, body: RuleExperiment) -> str:
    data = [
        "rule-grid-v1",
        str(key),
        seed,
        rules.model_dump(mode="json"),
        body.model_dump(mode="json"),
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _rule_score(report: RuleReport) -> Score:
    def total(portfolio: str) -> Decimal | None:
        values = [x.net_r for x in report.trades if x.portfolio == portfolio]
        if not values or any(x is None for x in values):
            return None
        return sum((x for x in values if x is not None), Decimal(0))

    return Score(
        candidate=report.parameters.reward_atr, fixed_net_r=total("FIXED"), atr_net_r=total("ATR")
    )


@router.post("/runs", response_model=Run, status_code=201)
def submit_run(request: Request, run: RunRequest) -> Run:
    owner = _owner(request)
    if owner is not None:
        run = run.model_copy(update={"id": uuid5(NAMESPACE_URL, f"workspace:{owner}:{run.id}")})
    engine = _engine(request, WRITERS, {MODE_EXECUTE[run.mode]})
    if run.sampler in ("historical_research", "optuna_history"):
        _require_historical_research(request)
        study = run.historical_study
        if owner is not None and study and study.commission_basis != "SCENARIO":
            raise HTTPException(403, "historical_account_costs_owner_only")
        if request.app.state.settings.owner_research_chart_root is None:
            raise HTTPException(503, "research_chart_unconfigured")
    rule_hash = None
    if run.experiment is not None:
        _engine(request, WRITERS, {"backtest_execute"})
        rules = _read_rules(request, run.strategy_id)
        try:
            run_experiment(run.strategy_id, rules, run.experiment)
        except ValueError as exc:
            raise HTTPException(422, "invalid_rule_experiment") from exc
        rule_hash = _rule_hash(run.strategy_id, run.seed, rules, run.experiment)
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(239007)"))
        existing = _runs(conn, run.id, owner=owner, modes=(run.mode,))
        if existing:
            if any(
                existing[0].model_dump()[k] != v
                for k, v in run.model_dump(exclude={"experiment"}).items()
            ) or (
                rule_hash
                and rule_hash
                != conn.scalar(
                    text("SELECT input_sha256 FROM research_jobs WHERE id=:key"), {"key": run.id}
                )
            ):
                raise HTTPException(409, "run_identity_conflict")
            return existing[0]
        spec = conn.scalar(
            text(
                "SELECT spec FROM workspace_scoped_strategies WHERE id=:id "
                "AND owner_login IS NOT DISTINCT FROM :owner"
            ),
            {"id": run.strategy_id, "owner": owner},
        )
        if spec is None:
            raise HTTPException(404, "strategy_missing")
        saved_rules = Draft.model_validate(spec).rules
        if run.sampler in ("historical_research", "optuna_history"):
            if saved_rules is None:
                raise HTTPException(409, "research_rules_missing")
            rule_hash = _historical_identity(
                run.id, run.strategy_id, saved_rules, run.historical_study
            )
            if run.sampler == "optuna_history":
                rule_hash = _history_grid_hash(rule_hash, run.seed)
        elif saved_rules is not None and not rule_hash:
            raise HTTPException(409, "rule_draft_requires_policy_runner")
        if run.sampler in ("optuna_grid", "optuna_rules", "optuna_history") and not _pilot_enabled(
            request
        ):
            raise HTTPException(503, "pilot_unavailable")
        queued = conn.execute(
            text("""
            SELECT count(*) total,count(*) FILTER (WHERE r.owner_login=:owner) own
            FROM workspace_scoped_runs r JOIN research_jobs j ON j.id=r.id
            WHERE j.status IN ('queued','running')
        """),
            {"owner": owner},
        ).one()
        if queued.total >= 25 or owner is not None and queued.own >= 4:
            raise HTTPException(409, "workspace_queue_full")
        if conn.scalar(text("SELECT id FROM research_jobs WHERE id=:id"), {"id": run.id}):
            raise HTTPException(409, "run_identity_conflict")
        fingerprint = hashlib.sha256(
            (
                "synthetic-workspace-v1:" + run.model_dump_json(exclude={"id", "historical_study"})
            ).encode()
        ).hexdigest()
        try:
            research_jobs.submit(conn, run.id, rule_hash or fingerprint, run.seed)
        except ValueError:
            raise HTTPException(409, "run_identity_conflict") from None
        conn.execute(
            text(
                """
                INSERT INTO workspace_runs (id,strategy_id,mode,candidates)
                VALUES (:id,:strategy_id,:mode,:candidates)
            """
                if owner is None
                else """
                INSERT INTO workspace_member_runs (id,strategy_id,mode,candidates,owner_login)
                VALUES (:id,:strategy_id,:mode,:candidates,:owner)
            """
            ),
            {**run.model_dump(exclude={"seed"}), "owner": owner},
        )
        if run.sampler != "sequential":
            initial: dict[str, object] = {"sampler": run.sampler}
            if run.experiment:
                initial["experiment"] = run.experiment.model_dump(mode="json")
            if run.owner_study:
                initial["owner_study"] = run.owner_study.model_dump(mode="json")
            if run.historical_study:
                initial["historical_study"] = run.historical_study.model_dump(mode="json")
            conn.execute(
                text("UPDATE research_jobs SET checkpoint=CAST(:data AS jsonb) WHERE id=:id"),
                {"data": json.dumps(initial), "id": run.id},
            )
        append_event(conn, "workspace.run.submit", {"id": str(run.id), "actor": owner})
        return _find(conn, run.id, owner=owner)


def _score(draft: Draft, seed: int, candidate: int) -> Score:
    fixed, atr = simulate(
        seed,
        candidate,
        spread_ticks=draft.spread_ticks,
        fee_minor=draft.fee_minor,
        atr_ticks=draft.atr_ticks,
    )
    return Score(
        candidate=candidate,
        fixed_net_r=fixed.net_r,
        atr_net_r=atr.net_r,
        fixed=PortfolioMetrics.from_trade(fixed),
        atr=PortfolioMetrics.from_trade(atr),
    )


def _process(
    engine: Engine, key: UUID, *, owner: str | None = None, chart_root: Path | None = None
) -> Run:
    with engine.begin() as conn:
        run = _find(conn, key, owner=owner)
        lease = research_jobs.claim(
            conn,
            180 if run.sampler in ("historical_research", "optuna_history") else 30,
            job_id=key,
        )
        if lease is None:
            raise HTTPException(409, "run_not_available")
    if run.sampler == "owner_replay":
        return _process_owner_study(engine, run, lease, owner=owner)
    if run.sampler in ("historical_research", "optuna_history"):
        return _process_historical_study(engine, run, lease, chart_root, owner=owner)
    with engine.connect() as conn:
        draft = Draft.model_validate(
            conn.scalar(
                text(
                    "SELECT spec FROM workspace_scoped_strategies WHERE id=:id "
                    "AND owner_login IS NOT DISTINCT FROM :owner"
                ),
                {"id": run.strategy_id, "owner": owner},
            )
        )
    end = min(run.candidates, lease.position + (5 if run.sampler == "optuna_rules" else 25))
    best = run.best
    surfaces = TypeAdapter(list[CandidatePoint]).validate_python(
        lease.checkpoint.get("surface", [])
    )
    indices = list(range(lease.position, end))
    objectives: dict[int, Score] = {}
    if run.sampler == "optuna_rules":
        try:
            body = RuleExperiment.model_validate(lease.checkpoint["experiment"])
            if (
                not draft.rules
                or len(surfaces) != lease.position
                or lease.input_sha256 != _rule_hash(run.strategy_id, run.seed, draft.rules, body)
            ):
                raise ValueError("Rule input drift")
            indices = TypeAdapter(list[int]).validate_json(
                optuna_pilot.pilot_section(
                    {
                        "sampler": run.sampler,
                        "history": lease.checkpoint.get("surface", []),
                        "seed": run.seed,
                        "end": end,
                    }
                ),
                strict=True,
            )
            if (
                len(indices) != end - lease.position
                or len({p.index for p in surfaces}.union(indices)) != end
                or not all(1 <= n <= 20 for n in indices)
            ):
                raise ValueError("Invalid rule grid")
            for number in indices:
                report = run_experiment(
                    run.strategy_id, draft.rules, body.model_copy(update={"reward_atr": number})
                )
                objectives[number] = _rule_score(report)
        except (KeyError, OSError, ValueError, subprocess.SubprocessError):
            with engine.begin() as conn:
                if not research_jobs.finish(conn, lease, {"reason": "rule_pilot_failed"}, "failed"):
                    raise HTTPException(409, "run_lease_expired") from None
                append_event(conn, "workspace.run.rule_pilot_failed", {"id": str(key)})
                return _find(conn, key, owner=owner)
    if run.sampler == "optuna_grid":
        try:
            if len(surfaces) != lease.position:
                raise ValueError("Inconsistent pilot checkpoint")
            batch = TypeAdapter(list[CandidatePoint]).validate_json(
                optuna_pilot.pilot_section(
                    {
                        "seed": run.seed,
                        "end": end,
                        "history": lease.checkpoint.get("surface", []),
                        "costs": draft.model_dump(
                            include={"spread_ticks", "fee_minor", "atr_ticks"}
                        ),
                    }
                )
            )
            indices = [point.index for point in batch]
            if (
                len(indices) != end - lease.position
                or len({p.index for p in surfaces + batch}) != end
            ):
                raise ValueError("Repeated or incomplete trial batch")
            for point in batch:
                reference = _score(draft, run.seed, point.index)
                if (reference.atr_net_r, reference.fixed_net_r) != (
                    point.atr_net_r,
                    point.fixed_net_r,
                ):
                    raise ValueError("Objective mismatch")
        except (OSError, ValueError, subprocess.SubprocessError):
            with engine.begin() as conn:
                if not research_jobs.finish(conn, lease, {"reason": "pilot_failed"}, "failed"):
                    raise HTTPException(409, "run_lease_expired") from None
                append_event(conn, "workspace.run.pilot_failed", {"id": str(key)})
                return _find(conn, key, owner=owner)
    for candidate in indices:
        score = (
            objectives[candidate]
            if run.sampler == "optuna_rules"
            else _score(draft, run.seed, candidate)
        )
        if run.mode == "grid":
            surfaces.append(
                CandidatePoint(
                    index=candidate, fixed_net_r=score.fixed_net_r, atr_net_r=score.atr_net_r
                )
            )
        if score.atr_net_r is not None and (
            best is None or best.atr_net_r is None or score.atr_net_r > best.atr_net_r
        ):
            best = score
    payload: dict[str, object] = {
        "best": json.loads(best.model_dump_json()) if best is not None else None,
        "sampler": run.sampler,
        "surface": [point.model_dump(mode="json") for point in surfaces],
    }
    if run.sampler == "optuna_rules":
        payload["experiment"] = lease.checkpoint["experiment"]
    with engine.begin() as conn:
        if not research_jobs.checkpoint(conn, lease, end, payload, lease_seconds=30):
            raise HTTPException(409, "run_lease_expired")
        if end == run.candidates:
            if not research_jobs.finish(conn, lease, payload, "done"):
                raise HTTPException(409, "run_lease_expired")
        else:
            conn.execute(
                text(
                    "UPDATE research_jobs SET status='queued',lease=NULL,lease_until=NULL "
                    "WHERE id=:id AND lease=:lease"
                ),
                {"id": key, "lease": lease.lease_id},
            )
        append_event(
            conn,
            "workspace.run.checkpoint",
            {
                "id": str(key),
                "position": end,
                "input_sha256": lease.input_sha256,
                "sampler": run.sampler,
                "researcher": owner,
                "tested_indices": indices,
                "provenance": run.provenance,
            },
        )
        return _find(conn, key, owner=owner)


def _historical_identity(
    job_id: UUID,
    strategy_id: UUID,
    rules: ResearchRules,
    params: HistoricalStudy | None,
) -> str:
    return hashlib.sha256(
        json.dumps(
            [
                "historical-research-v1",
                str(job_id),
                str(strategy_id),
                rules.model_dump(mode="json"),
                params.model_dump(mode="json") if params else None,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def _history_grid_hash(base: str, seed: int) -> str:
    return hashlib.sha256(f"optuna-history-v1:{seed}:{base}".encode()).hexdigest()


def _history_step(
    engine: Engine,
    run: Run,
    lease: research_jobs.ResearchLease,
    root: Path | None,
    rules: ResearchRules | None,
    owner: str | None,
) -> Run:
    params = run.historical_study
    rows = run.grid_rows or []
    renewed = monotonic()

    def renew() -> None:
        nonlocal renewed
        if monotonic() - renewed >= 5:
            with engine.begin() as conn:
                if not research_jobs.checkpoint(
                    conn, lease, lease.position, lease.checkpoint, lease_seconds=180
                ):
                    raise HTTPException(409, "run_lease_expired")
            renewed = monotonic()

    reason = "input_drift"
    try:
        if (
            not root
            or not params
            or not rules
            or lease.position != len(rows)
            or not 0 <= len(rows) < 4
            or lease.input_sha256
            != _history_grid_hash(
                _historical_identity(run.id, run.strategy_id, rules, params), run.seed
            )
        ):
            raise ValueError("Invalid history checkpoint")
        reason = "pilot_failed"
        choice = historical_grid.plan(run.seed, rows).choices[lease.position]
        reason = "unqualified_or_changed_window"
        report = historical_study(
            root,
            run.strategy_id,
            rules,
            historical_grid.parameters(params, choice),
            heartbeat=renew,
        )
        rows = [*rows, historical_grid.observe(report, rows)]
        reason = "pilot_failed"
        payload = {**lease.checkpoint, "grid_rows": [row.model_dump(mode="json") for row in rows]}
        if len(rows) == 4:
            payload["grid_fronts"] = historical_grid.plan(run.seed, rows).fronts
    except (ValueError, OSError, subprocess.SubprocessError):
        with engine.begin() as conn:
            if not research_jobs.finish(conn, lease, {"reason": reason}, "failed"):
                raise HTTPException(409, "run_lease_expired") from None
            append_event(
                conn, "workspace.run.history_grid_failed", {"id": str(run.id), "reason": reason}
            )
            return _find(conn, run.id, owner=owner)
    with engine.begin() as conn:
        if not research_jobs.checkpoint(conn, lease, len(rows), payload, lease_seconds=30):
            raise HTTPException(409, "run_lease_expired")
        if len(rows) == 4:
            if not research_jobs.finish(conn, lease, payload, "done"):
                raise HTTPException(409, "run_lease_expired")
        else:
            conn.execute(
                text(
                    "UPDATE research_jobs SET status='queued',lease=NULL,lease_until=NULL "
                    "WHERE id=:id AND lease=:lease"
                ),
                {"id": run.id, "lease": lease.lease_id},
            )
        append_event(
            conn,
            "workspace.run.history_grid",
            {
                "id": str(run.id),
                "position": len(rows),
                "source_sha256": rows[-1].source,
                "input_sha256": lease.input_sha256,
            },
        )
        return _find(conn, run.id, owner=owner)


def _process_historical_study(
    engine: Engine,
    run: Run,
    lease: research_jobs.ResearchLease,
    chart_root: Path | None,
    *,
    owner: str | None,
) -> Run:
    with engine.connect() as conn:
        draft = conn.scalar(
            text(
                "SELECT spec FROM workspace_scoped_strategies WHERE id=:id "
                "AND owner_login IS NOT DISTINCT FROM :owner"
            ),
            {"id": run.strategy_id, "owner": owner},
        )
    rules = Draft.model_validate(draft).rules if draft else None
    if run.sampler == "optuna_history":
        return _history_step(engine, run, lease, chart_root, rules, owner)
    params = run.historical_study
    report = None
    reason = "input_drift"
    last_renewed = monotonic()

    def renew_historical_lease() -> None:
        nonlocal last_renewed
        if monotonic() - last_renewed >= 5:
            with engine.begin() as conn:
                if not research_jobs.checkpoint(
                    conn, lease, lease.position, lease.checkpoint, lease_seconds=180
                ):
                    raise HTTPException(409, "run_lease_expired")
            last_renewed = monotonic()

    if chart_root is None:
        reason = "research_chart_unconfigured"
    elif (
        rules
        and params
        and lease.input_sha256
        == _historical_identity(
            run.id,
            run.strategy_id,
            rules,
            params,
        )
    ):
        try:
            report = historical_study(
                chart_root, run.strategy_id, rules, params, heartbeat=renew_historical_lease
            )
        except (ValueError, OSError):
            reason = "invalid_or_missing_historical_evidence"
    with engine.begin() as conn:
        if report is None:
            if not research_jobs.finish(conn, lease, {"reason": reason}, "failed"):
                raise HTTPException(409, "run_lease_expired")
        else:
            if not research_jobs.checkpoint(conn, lease, 1, lease.checkpoint, lease_seconds=30):
                raise HTTPException(409, "run_lease_expired")
            if not research_jobs.finish(
                conn,
                lease,
                {"historical_report": report.model_dump(mode="json")},
                "done",
            ):
                raise HTTPException(409, "run_lease_expired")
            append_event(
                conn,
                "workspace.run.historical_research",
                {
                    "id": str(run.id),
                    "input_sha256": lease.input_sha256,
                    "source_sha256": report.source_sha256,
                    "execution": report.execution,
                },
            )
        return _find(conn, run.id, owner=owner)


def _process_owner_study(
    engine: Engine, run: Run, lease: research_jobs.ResearchLease, *, owner: str | None
) -> Run:
    params = run.owner_study
    if params is None:
        raise HTTPException(409, "owner_study_missing")
    plan = RunRequest(
        id=run.id,
        strategy_id=run.strategy_id,
        mode="replay",
        sampler="owner_replay",
        seed=run.seed,
        candidates=1,
        owner_study=params,
    )
    identity = hashlib.sha256(
        (
            "synthetic-workspace-v1:" + plan.model_dump_json(exclude={"id", "historical_study"})
        ).encode()
    ).hexdigest()
    with engine.begin() as conn:
        if identity != lease.input_sha256:
            if not research_jobs.finish(conn, lease, {"reason": "input_drift"}, "failed"):
                raise HTTPException(409, "run_lease_expired")
            return _find(conn, run.id, owner=owner)
    report = execute_owner_study(run.strategy_id, params, run.seed)
    with engine.begin() as conn:
        if not research_jobs.checkpoint(conn, lease, 1, lease.checkpoint, lease_seconds=30):
            raise HTTPException(409, "run_lease_expired")
        if not research_jobs.finish(
            conn, lease, {"owner_report": report.model_dump(mode="json")}, "done"
        ):
            raise HTTPException(409, "run_lease_expired")
        append_event(
            conn,
            "workspace.run.owner_replay",
            {
                "id": str(run.id),
                "input_sha256": identity,
                "provenance": report.provenance,
            },
        )
        return _find(conn, run.id, owner=owner)


@router.post("/runs/{key}/{action}", response_model=Run)
def act(
    request: Request,
    key: UUID,
    action: Literal["process", "cancel", "resume"],
) -> Run:
    owner = _owner(request)
    engine = _engine(request, WRITERS, set(MODE_EXECUTE.values()))
    try:
        with engine.connect() as conn:
            run = _find(conn, key, owner=owner)
        _engine(request, WRITERS, {MODE_EXECUTE[run.mode]})
        if run.sampler in ("historical_research", "optuna_history"):
            _require_historical_research(request)
        if run.sampler == "optuna_history" and action != "cancel" and not _pilot_enabled(request):
            raise HTTPException(503, "pilot_unavailable")
        if run.sampler == "optuna_rules" and action != "cancel":
            _engine(request, WRITERS, {"backtest_execute"})
        if action == "process":
            if request.app.state.settings.research_worker_only:
                raise HTTPException(409, "research_worker_only")
            settings: Settings = request.app.state.settings
            return _process(engine, key, owner=owner, chart_root=settings.owner_research_chart_root)
        with engine.begin() as conn:
            transition = research_jobs.cancel if action == "cancel" else research_jobs.resume
            if not transition(conn, key):
                raise HTTPException(409, "invalid_run_transition")
            append_event(conn, "workspace.run." + action, {"id": str(key)})
            return _find(conn, key, owner=owner)
    except SQLAlchemyError:
        raise HTTPException(503, "workspace_db_unavailable") from None


@router.get("/audit", response_model=list[AuditRow])
def audit(request: Request) -> list[AuditRow]:
    with _engine(request, {"owner", "operator"}).connect() as conn:
        return [
            AuditRow(index=row.chain_index, action=row.action, occurred_at=row.occurred_at)
            for row in conn.execute(
                text("""
                SELECT chain_index,action,occurred_at FROM audit_events
                WHERE chain_index IS NOT NULL AND action LIKE 'workspace.%'
                ORDER BY chain_index DESC LIMIT 50
            """)
            )
        ]


@router.get("/ai/registry", response_model=list[ModelCard])
def model_registry(request: Request) -> list[ModelCard]:
    _engine(request, READERS, {"ai", "ai_execute"})
    return cards()


@router.get("/ai/runs", response_model=list[CouncilResult])
def ai_runs(request: Request) -> list[CouncilResult]:
    with _engine(request, READERS, {"ai", "ai_execute"}).connect() as conn:
        return council_history(conn, owner=_owner(request))


@router.post("/ai/runs", response_model=CouncilResult, status_code=201)
def ai_run(request: Request, body: CouncilRequest) -> CouncilResult:
    owner = _owner(request)
    with _engine(request, WRITERS, {"ai_execute"}).begin() as conn:
        if owner is not None and body.panel != "research":
            raise HTTPException(403, "workspace_forbidden")
        return run_council(conn, body.panel, owner=owner, scenario=body.scenario)


@router.get("/signals", response_model=list[SignalRecord])
def signals(request: Request) -> list[SignalRecord]:
    with _engine(request, READERS, {"scanner"}).connect() as conn:
        return signals_as_of(conn, datetime.now(UTC), delegated=_member(request) is not None)


@router.post("/signals", response_model=SignalRecord, status_code=201)
def create_signal(request: Request, body: SignalDocument) -> SignalRecord:
    if body.share_scanner and getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "workspace_forbidden")
    with _engine(request, WRITERS).begin() as conn:
        try:
            return publish(conn, body, datetime.now(UTC))
        except SignalConflict:
            raise HTTPException(409, "signal_conflict") from None


def _paper_owner(request: Request) -> Engine:
    if _member(request) is not None or request.app.state.settings.production_sessions:
        raise HTTPException(403, "paper_not_enabled")
    return _engine(request, {"owner"})


@router.get("/signals/{key}/paper", response_model=list[paper.PaperRecord])
def paper_history(request: Request, key: UUID) -> list[paper.PaperRecord]:
    with _paper_owner(request).connect() as conn:
        return paper.recent(conn, key)


@router.post("/signals/{key}/paper", response_model=paper.PaperRecord)
def paper_step(request: Request, key: UUID, body: paper.PaperInput) -> paper.PaperRecord:
    with _paper_owner(request).begin() as conn:
        try:
            return paper.advance(conn, key, body)
        except paper.PaperConflict:
            raise HTTPException(409, "paper_state_conflict") from None


@router.get("/owner-fixtures", response_model=list[ReviewedFixture])
def owner_fixtures(request: Request) -> list[ReviewedFixture]:
    with _engine(request, {"owner"}).connect() as conn:
        return list_fixtures(conn)


@router.post("/owner-fixtures", response_model=ReviewedFixture, status_code=201)
def approve_fixture(request: Request, body: OwnerFixture) -> ReviewedFixture:
    with _engine(request, {"owner"}).begin() as conn:
        auth: Auth | None = request.app.state.auth
        if auth is None or auth.fixture_key is None:
            raise HTTPException(503, "fixture_signing_unconfigured")
        if body.dataset is not None:
            settings: Settings = request.app.state.settings
            root = settings.owner_research_chart_root
            if root is None:
                raise HTTPException(503, "research_chart_unconfigured")
            day = datetime.fromtimestamp(body.from_time, UTC).date()
            try:
                source = chart(root / body.dataset, body.timeframe, day, body.dataset)
            except (OSError, ValueError):
                raise HTTPException(422, "research_chart_invalid") from None
            stamps = {candle.time for candle in source.candles}
            if (
                source.source_sha256 != body.source_sha256
                or not {
                    body.from_time,
                    body.through_time,
                    *(mark.display_time for mark in body.marks),
                }
                <= stamps
            ):
                raise HTTPException(422, "research_chart_mismatch")
        return save_fixture(conn, body, auth.fixture_key)


@router.get("/chart/{symbol}/{period}/{day}", response_model=ChartSnapshot)
def owner_chart(
    request: Request,
    symbol: Literal["XAUUSD.p"],
    period: Frame,
    day: date,
    dataset: Dataset = "reviewed",
) -> ChartSnapshot:
    if getattr(request.state, "verified_role", None) != "owner":
        raise HTTPException(403, "workspace_forbidden")
    settings: Settings = request.app.state.settings
    root = settings.owner_chart_root
    if dataset != "reviewed":
        research_root = settings.owner_research_chart_root
        root = research_root / dataset if research_root is not None else None
    if root is None:
        raise HTTPException(503, "reviewed_chart_unconfigured")
    try:
        return chart(root, period, day, dataset)
    except FileNotFoundError:
        raise HTTPException(404, "reviewed_chart_missing") from None
    except (OSError, ValueError):
        raise HTTPException(422, "reviewed_chart_invalid") from None

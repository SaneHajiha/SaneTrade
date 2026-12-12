"""Authenticated research drafts and resumable synthetic workbench."""

import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from random import Random
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from packages.strategy_core.backtest import ReplayTrade, ResearchAccount, tick_backtest
from packages.strategy_core.costs import ObservedQuote, Scenario
from packages.strategy_core.signals import Signal
from services.api import research_jobs
from services.api.audit import append_event
from services.api.auth import Auth
from services.api.owner_chart import ChartSnapshot, Dataset, Frame, chart
from services.api.owner_fixtures import OwnerFixture, ReviewedFixture, list_fixtures, save_fixture
from services.api.settings import Settings
from services.api.workspace_advisory import (
    CouncilRequest,
    CouncilResult,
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


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9‌ ؀-ۿ_-]+$")
    spread_ticks: int = Field(ge=0, le=6)
    fee_minor: int = Field(ge=0, le=10)
    atr_ticks: int = Field(ge=2, le=8)
    parent_id: UUID | None = None
    change_reason: str | None = Field(default=None, max_length=500)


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
    seed: int = Field(ge=0, le=2**31 - 1)
    candidates: int = Field(ge=1, le=1000)

    @model_validator(mode="after")
    def replay_size(self) -> "RunRequest":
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


class Run(BaseModel):
    id: UUID
    strategy_id: UUID
    mode: Literal["replay", "grid"]
    status: Literal["queued", "running", "cancelled", "failed", "done"]
    seed: int
    position: int
    candidates: int
    best: Score | None
    provenance: Literal["SYNTHETIC"] = "SYNTHETIC"


class AuditRow(BaseModel):
    index: int
    action: str
    occurred_at: datetime


def _engine(request: Request, allowed: set[str]) -> Engine:
    if getattr(request.state, "verified_role", None) not in allowed:
        raise HTTPException(403, "workspace_forbidden")
    database: Engine | None = request.app.state.engine
    if database is None:
        raise HTTPException(503, "database_unconfigured")
    return database


@router.get("/strategies", response_model=list[Version])
def strategies(request: Request) -> list[Version]:
    with _engine(request, READERS).connect() as conn:
        rows = conn.execute(
            text("""
            SELECT id,parent_id,spec,created_at FROM workspace_strategies
            ORDER BY created_at DESC,id LIMIT 100
        """)
        )
        return [
            Version(id=row.id, parent_id=row.parent_id, created_at=row.created_at, **row.spec)
            for row in rows
        ]


@router.post("/strategies", response_model=Version, status_code=201)
def create_strategy(request: Request, draft: Draft) -> Version:
    with _engine(request, WRITERS).begin() as conn:
        if (
            draft.parent_id
            and conn.scalar(
                text("SELECT id FROM workspace_strategies WHERE id=:id"), {"id": draft.parent_id}
            )
            is None
        ):
            raise HTTPException(404, "parent_missing")
        return _insert_strategy(conn, draft)


def _insert_strategy(conn: Connection, draft: Draft, source: UUID | None = None) -> Version:
    key = uuid4()
    at = conn.execute(
        text("""
                INSERT INTO workspace_strategies (id,parent_id,spec)
                VALUES (:id,:parent,CAST(:spec AS jsonb)) RETURNING created_at
        """),
        {
            "id": key,
            "parent": draft.parent_id,
            "spec": draft.model_dump_json(exclude={"parent_id"}),
        },
    ).scalar_one()
    if source is not None:
        append_event(conn, "workspace.strategy.restore", {"id": str(key), "source": str(source)})
    else:
        append_event(conn, "workspace.strategy.create", {"id": str(key)})
    return Version(id=key, created_at=at, **draft.model_dump())


@router.post("/strategies/{source}/restore", response_model=Version, status_code=201)
def restore_strategy(request: Request, source: UUID, body: RestoreDraft) -> Version:
    with _engine(request, WRITERS).begin() as conn:
        versions = dict(
            conn.execute(
                text("SELECT id,spec FROM workspace_strategies WHERE id IN (:current,:source)"),
                {"current": body.current, "source": source},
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
        return _insert_strategy(conn, draft, source)


def _runs(conn: Connection, key: UUID | None = None) -> list[Run]:
    rows = conn.execute(
        text("""
            SELECT r.id,r.strategy_id,r.mode,r.candidates,j.status,j.seed,j.position,j.checkpoint
            FROM workspace_runs r JOIN research_jobs j ON j.id=r.id
            WHERE CAST(:id AS uuid) IS NULL OR r.id=:id
            ORDER BY j.created_at DESC,r.id LIMIT 50
        """),
        {"id": key},
    ).mappings()
    return [Run(**row, best=row["checkpoint"].get("best")) for row in rows]


def _find(conn: Connection, key: UUID) -> Run:
    found = _runs(conn, key)
    if not found:
        raise HTTPException(404, "run_missing")
    return found[0]


@router.get("/runs", response_model=list[Run])
def runs(request: Request) -> list[Run]:
    with _engine(request, READERS).connect() as conn:
        results = _runs(conn)
    member = getattr(request.state, "managed_principal", None)
    if member is None:
        return results
    return [
        result
        for result in results
        if ("optimization" if result.mode == "grid" else "backtest") in member[2]
    ]


@router.get("/runs/{key}/report/{kind}", response_class=Response)
def run_report(request: Request, key: UUID, kind: Literal["json", "csv"]) -> Response:
    with _engine(request, READERS).connect() as conn:
        result = _find(conn, key)
    if result.status != "done" or result.best is None:
        raise HTTPException(409, "run_result_unavailable")
    report = result.model_dump(mode="json")
    report["aggregate_metrics_unavailable"] = [
        "win_rate",
        "profit_factor",
        "expectancy",
        "drawdown",
        "sharpe",
        "calmar",
    ]
    report["aggregate_metrics_reason"] = "SINGLE_FIXTURE_PER_PORTFOLIO"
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


@router.post("/runs", response_model=Run, status_code=201)
def submit_run(request: Request, run: RunRequest) -> Run:
    with _engine(request, WRITERS).begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(239007)"))
        existing = _runs(conn, run.id)
        if existing:
            if any(getattr(existing[0], k) != v for k, v in run.model_dump().items()):
                raise HTTPException(409, "run_identity_conflict")
            return existing[0]
        if (
            conn.scalar(
                text("SELECT id FROM workspace_strategies WHERE id=:id"), {"id": run.strategy_id}
            )
            is None
        ):
            raise HTTPException(404, "strategy_missing")
        if (
            conn.execute(
                text("""
            SELECT count(*) FROM workspace_runs r JOIN research_jobs j ON j.id=r.id
            WHERE j.status IN ('queued','running')
        """)
            ).scalar_one()
            >= 25
        ):
            raise HTTPException(409, "workspace_queue_full")
        fingerprint = hashlib.sha256(
            ("synthetic-workspace-v1:" + run.model_dump_json(exclude={"id"})).encode()
        ).hexdigest()
        research_jobs.submit(conn, run.id, fingerprint, run.seed)
        conn.execute(
            text("""
                INSERT INTO workspace_runs (id,strategy_id,mode,candidates)
                VALUES (:id,:strategy_id,:mode,:candidates)
            """),
            run.model_dump(exclude={"seed"}),
        )
        append_event(conn, "workspace.run.submit", {"id": str(run.id)})
        return _find(conn, run.id)


def _score(draft: Draft, seed: int, candidate: int) -> Score:
    start = datetime(2026, 3, 16, tzinfo=UTC)
    rng = Random(f"SYNTHETIC:{seed}")  # noqa: S311 - reproducible scenario
    prices = (99, *(rng.randint(82, 145) for _ in range(24)), 145)
    quotes = tuple(
        ObservedQuote(start + timedelta(seconds=index), price, price + draft.spread_ticks)
        for index, price in enumerate(prices, 1)
    )
    fee = Decimal(draft.fee_minor) / 10
    multiple = Decimal(1) + Decimal(candidate) / 1000
    fixed, atr = tick_backtest(
        (Signal("workspace-synthetic-v1", start, "LONG", 1, "trend", Decimal(100), Decimal(120)),),
        quotes,
        scenario=Scenario("base", Decimal(1), 0, 0, fee, fee, timedelta()),
        account=ResearchAccount(Decimal("0.01"), Decimal(1), Decimal(1), Decimal(20), Decimal(8)),
        pip_size=Decimal("0.01"),
        entry_atr_ticks={"workspace-synthetic-v1": Decimal(draft.atr_ticks)},
        atr_reward_multiple=multiple,
        rollovers=(),
    )
    return Score(
        candidate=candidate,
        fixed_net_r=fixed.net_r,
        atr_net_r=atr.net_r,
        fixed=PortfolioMetrics.from_trade(fixed),
        atr=PortfolioMetrics.from_trade(atr),
    )


def _process(engine: Engine, key: UUID) -> Run:
    with engine.begin() as conn:
        run = _find(conn, key)
        lease = research_jobs.claim(conn, 30, job_id=key)
        if lease is None:
            raise HTTPException(409, "run_not_available")
        draft = Draft.model_validate(
            conn.scalar(
                text("SELECT spec FROM workspace_strategies WHERE id=:id"), {"id": run.strategy_id}
            )
        )
    end = min(run.candidates, lease.position + 25)
    best = run.best
    for candidate in range(lease.position, end):
        score = _score(draft, run.seed, candidate)
        if score.atr_net_r is not None and (
            best is None or best.atr_net_r is None or score.atr_net_r > best.atr_net_r
        ):
            best = score
    payload: dict[str, object] = {
        "best": json.loads(best.model_dump_json()) if best is not None else None
    }
    with engine.begin() as conn:
        if not research_jobs.checkpoint(conn, lease, end, payload, lease_seconds=30):
            raise HTTPException(409, "run_lease_expired")
        if end == run.candidates:
            research_jobs.finish(conn, lease, payload, "done")
        else:
            conn.execute(
                text(
                    "UPDATE research_jobs SET status='queued',lease=NULL,lease_until=NULL "
                    "WHERE id=:id AND lease=:lease"
                ),
                {"id": key, "lease": lease.lease_id},
            )
        append_event(conn, "workspace.run.checkpoint", {"id": str(key), "position": end})
        return _find(conn, key)


@router.post("/runs/{key}/{action}", response_model=Run)
def act(
    request: Request,
    key: UUID,
    action: Literal["process", "cancel", "resume"],
) -> Run:
    engine = _engine(request, WRITERS)
    try:
        if action == "process":
            return _process(engine, key)
        with engine.begin() as conn:
            _find(conn, key)
            transition = research_jobs.cancel if action == "cancel" else research_jobs.resume
            if not transition(conn, key):
                raise HTTPException(409, "invalid_run_transition")
            append_event(conn, "workspace.run." + action, {"id": str(key)})
            return _find(conn, key)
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


@router.get("/ai/runs", response_model=list[CouncilResult])
def ai_runs(request: Request) -> list[CouncilResult]:
    with _engine(request, READERS).connect() as conn:
        return council_history(conn)


@router.post("/ai/runs", response_model=CouncilResult, status_code=201)
def ai_run(request: Request, body: CouncilRequest) -> CouncilResult:
    with _engine(request, WRITERS).begin() as conn:
        return run_council(conn, body.panel)


@router.get("/signals", response_model=list[SignalRecord])
def signals(request: Request) -> list[SignalRecord]:
    with _engine(request, READERS).connect() as conn:
        return signals_as_of(conn, datetime.now(UTC))


@router.post("/signals", response_model=SignalRecord, status_code=201)
def create_signal(request: Request, body: SignalDocument) -> SignalRecord:
    with _engine(request, WRITERS).begin() as conn:
        try:
            return publish(conn, body, datetime.now(UTC))
        except SignalConflict:
            raise HTTPException(409, "signal_conflict") from None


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

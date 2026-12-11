from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.api.capture_status import CaptureStatus, read_capture_status
from services.api.data_center import ChunkPage, describe_month
from services.api.db import connect
from services.api.settings import Settings
from services.api.telemetry import install as install_telemetry
from services.api.telemetry import queue_metrics


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "degraded"]
    database: Literal["reachable", "unavailable", "unconfigured"]


class Problem(BaseModel):
    code: str
    correlation_id: UUID


def require_role(request: Request, allowed: frozenset[str]) -> bool:
    # Only future authentication middleware can set this state.
    role = getattr(request.state, "verified_role", None)
    return isinstance(role, str) and role in allowed


def make_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = connect(config)
        try:
            yield
        finally:
            if app.state.engine is not None:
                app.state.engine.dispose()

    app = FastAPI(title="SaneTrade API", version="0.1.0", lifespan=lifespan)
    requests: dict[str, deque[float]] = defaultdict(deque)

    @app.middleware("http")
    async def identify_and_limit(request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            correlation = UUID(request.headers.get("X-Correlation-ID", ""))
        except ValueError:
            correlation = uuid4()
        request.state.correlation_id = correlation
        now = monotonic()
        cutoff = now - config.rate_window_seconds
        peer = request.client.host if request.client else "unknown"
        if len(requests) >= 1024:
            for address in tuple(requests):
                if requests[address][-1] <= cutoff:
                    del requests[address]
            if len(requests) >= 1024 and peer not in requests:
                peer = "overflow"
        recent = requests[peer]
        while recent and recent[0] <= cutoff:
            recent.popleft()
        response: Response
        if len(recent) >= config.rate_limit:
            response = JSONResponse(
                Problem(code="rate_limited", correlation_id=correlation).model_dump(mode="json"),
                status_code=429,
                headers={"Retry-After": str(config.rate_window_seconds)},
            )
        else:
            recent.append(now)
            response = await call_next(request)
        response.headers["X-Correlation-ID"] = str(correlation)
        return response

    @app.get("/health", response_model=Health)
    def health() -> Health:
        return Health()

    @app.get("/v1/capture-status", response_model=CaptureStatus)
    def capture_status() -> CaptureStatus:
        return read_capture_status(config.capture_status_file)

    @app.get("/ready", response_model=Readiness, responses={503: {"model": Readiness}})
    async def ready(response: Response) -> Readiness:
        engine = app.state.engine
        if engine is None:
            response.status_code = 503
            return Readiness(status="degraded", database="unconfigured")

        def ping() -> None:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))

        try:
            await run_in_threadpool(ping)
        except SQLAlchemyError:
            response.status_code = 503
            return Readiness(status="degraded", database="unavailable")
        return Readiness(status="ready", database="reachable")

    def authorized(request: Request) -> bool:
        return require_role(request, frozenset({"owner", "operator"}))

    @app.get("/v1/access-status", responses={403: {"model": Problem}})
    def access_status(request: Request, allowed: Annotated[bool, Depends(authorized)]) -> Response:
        if not allowed:
            data = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(data.model_dump(mode="json"), status_code=403)
        return Response(status_code=204)

    @app.get(
        "/v1/data/chunks",
        response_model=ChunkPage,
        responses={403: {"model": Problem}, 503: {"model": Problem}},
    )
    def data_chunks(
        request: Request,
        year: Annotated[int, Query(ge=1970, le=9999)],
        month: Annotated[int, Query(ge=1, le=12)],
        page: Annotated[int, Query(ge=1)] = 1,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> ChunkPage | Response:
        if not require_role(request, frozenset({"owner", "operator", "researcher", "viewer"})):
            body = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=403)
        if config.lake_root is None:
            body = Problem(code="lake_unconfigured", correlation_id=request.state.correlation_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=503)
        return describe_month(config.lake_root, year, month, page, size)

    @app.get("/metrics", responses={403: {"model": Problem}, 503: {"model": Problem}})
    def metrics(request: Request) -> Response:
        if not authorized(request):
            body = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=403)
        engine = app.state.engine
        if engine is not None:
            try:
                with engine.connect() as conn:
                    return Response(queue_metrics(conn), media_type="text/plain")
            except SQLAlchemyError:
                pass
        body = Problem(code="metrics_unavailable", correlation_id=request.state.correlation_id)
        return JSONResponse(body.model_dump(mode="json"), status_code=503)

    if config.static_dir is not None:
        app.mount("/", StaticFiles(directory=config.static_dir, html=True), name="panel")
    install_telemetry(app)
    return app


app = make_app()

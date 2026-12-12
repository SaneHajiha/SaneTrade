from asyncio import timeout
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from sqlite3 import Error as SQLiteError
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.api.auth import Auth, LoginBody, LoginResult, Role
from services.api.capture_status import CaptureStatus, read_capture_status
from services.api.data_center import ChunkPage, describe_month
from services.api.db import connect
from services.api.notification_center import router as notification_router
from services.api.notification_recipients import router as recipient_router
from services.api.research_preview import ResearchPreview, build_preview
from services.api.research_report import EXTENSIONS, Export, export_report
from services.api.settings import Settings
from services.api.telemetry import install as install_telemetry
from services.api.telemetry import queue_metrics
from services.api.workspace import router as workspace_router

PRODUCTION_ORIGIN = "https://trade.sanehajiha.ir"
SESSION_COOKIE = "__Host-sanetrade"


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ready", "degraded"]
    database: Literal["reachable", "unavailable", "unconfigured"]


class Problem(BaseModel):
    code: str
    correlation_id: UUID


class SessionStatus(BaseModel):
    production: bool
    role: Role | None = None


def require_role(request: Request, allowed: frozenset[str]) -> bool:
    # Only future authentication middleware can set this state.
    role = getattr(request.state, "verified_role", None)
    return isinstance(role, str) and role in allowed


def make_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    if (config.auth_file is None) != (config.auth_counter_file is None):
        raise ValueError("Authentication provisioning requires both private files")
    if config.production_sessions and config.auth_file is None:
        raise ValueError("Production session authentication must be provisioned")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = connect(config)
        app.state.auth = (
            Auth(config.auth_file, config.auth_counter_file, production=config.production_sessions)
            if config.auth_file is not None and config.auth_counter_file is not None
            else None
        )
        try:
            yield
        finally:
            if app.state.engine is not None:
                app.state.engine.dispose()

    app = FastAPI(title="SaneTrade API", version="0.1.0", lifespan=lifespan)
    app.state.settings = config
    app.include_router(workspace_router)
    app.include_router(notification_router)
    app.include_router(recipient_router)
    requests: dict[str, deque[float]] = defaultdict(deque)

    @app.exception_handler(RequestValidationError)
    async def keep_auth_inputs_private(request: Request, error: RequestValidationError) -> Response:
        if request.url.path == "/v1/auth/login" or request.url.path.startswith("/v1/workspace/"):
            code = (
                "invalid_credentials" if request.url.path == "/v1/auth/login" else "invalid_input"
            )
            body = Problem(code=code, correlation_id=request.state.correlation_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=422)
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(SQLAlchemyError)
    async def unavailable_database(request: Request, error: SQLAlchemyError) -> Response:
        body = Problem(code="database_unavailable", correlation_id=request.state.correlation_id)
        return JSONResponse(body.model_dump(mode="json"), status_code=503)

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
            auth = app.state.auth
            authorization = request.headers.get("Authorization", "")
            scheme, _, bearer = authorization.partition(" ")
            if config.production_sessions:
                # This setting is used only behind the separate production TLS listener.
                if (
                    request.method not in {"GET", "HEAD", "OPTIONS"}
                    and request.headers.get("Origin") != PRODUCTION_ORIGIN
                ):
                    body = Problem(code="csrf_origin", correlation_id=correlation)
                    return JSONResponse(
                        body.model_dump(mode="json"),
                        status_code=403,
                        headers={"Cache-Control": "no-store", "X-Correlation-ID": str(correlation)},
                    )
                scheme, bearer = "bearer", request.cookies.get(SESSION_COOKIE, "")
            if auth is not None and scheme.lower() == "bearer" and len(bearer) == 43:
                request.state.verified_role = auth.role(bearer)
            if (
                config.production_sessions
                and request.url.path.startswith("/v1/")
                and request.url.path
                not in {"/v1/auth/login", "/v1/auth/session", "/v1/auth/logout"}
                and not require_role(request, frozenset({"owner", "operator"}))
            ):
                body = Problem(code="forbidden", correlation_id=correlation)
                return JSONResponse(
                    body.model_dump(mode="json"),
                    status_code=403,
                    headers={"Cache-Control": "no-store", "X-Correlation-ID": str(correlation)},
                )
            response = await call_next(request)
        response.headers["X-Correlation-ID"] = str(correlation)
        if request.url.path.startswith("/v1/workspace/") or (
            config.production_sessions and request.url.path.startswith("/v1/")
        ):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health", response_model=Health)
    def health() -> Health:
        return Health()

    @app.get("/v1/capture-status", response_model=CaptureStatus)
    def capture_status() -> CaptureStatus:
        return read_capture_status(config.capture_status_file)

    @app.websocket("/v1/live/capture-status")
    async def live_capture_status(socket: WebSocket) -> None:
        auth: Auth | None = app.state.auth
        token = socket.cookies.get(SESSION_COOKIE, "")
        if (
            not config.production_sessions
            or socket.headers.get("Origin") != PRODUCTION_ORIGIN
            or auth is None
            or len(token) != 43
            or auth.role(token) not in {"owner", "operator"}
        ):
            await socket.close(code=1008)
            return
        await socket.accept()
        try:
            while auth.role(token) in {"owner", "operator"}:
                capture = await run_in_threadpool(read_capture_status, config.capture_status_file)
                await socket.send_json(capture.model_dump(mode="json"))
                try:
                    async with timeout(10):
                        frame = await socket.receive()
                except TimeoutError:
                    continue
                if frame["type"] == "websocket.disconnect":
                    return
                break
            await socket.close(code=1008)
        except WebSocketDisconnect:
            return

    @app.get("/v1/research/synthetic-preview", response_model=ResearchPreview)
    def research_preview() -> ResearchPreview:
        return build_preview()

    @app.get("/v1/research/synthetic-report/{kind}", response_class=Response)
    def research_export(kind: Export) -> Response:
        return Response(
            export_report(kind),
            media_type=EXTENSIONS[kind],
            headers={
                "Content-Disposition": f'attachment; filename="sanetrade-synthetic.{kind}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post(
        "/v1/auth/login",
        response_model=LoginResult,
        responses={401: {"model": Problem}, 503: {"model": Problem}},
    )
    def login(
        request: Request, credentials: LoginBody, response: Response
    ) -> LoginResult | Response:
        auth: Auth | None = app.state.auth
        try:
            result = auth.login(credentials) if auth is not None else None
        except (OSError, SQLiteError):
            auth, result = None, None
        response.headers["Cache-Control"] = "no-store"
        if result is not None:
            if config.production_sessions:
                response.set_cookie(
                    SESSION_COOKIE,
                    result.access_token,
                    max_age=result.expires_in,
                    secure=True,
                    httponly=True,
                    samesite="strict",
                    path="/",
                )
                return result.model_copy(update={"access_token": ""})
            return result
        code = "auth_unavailable" if auth is None else "invalid_credentials"
        data = Problem(code=code, correlation_id=request.state.correlation_id)
        return JSONResponse(
            data.model_dump(mode="json"),
            status_code=503 if auth is None else 401,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/auth/logout", status_code=204)
    def logout(request: Request) -> Response:
        auth: Auth | None = app.state.auth
        scheme, _, bearer = request.headers.get("Authorization", "").partition(" ")
        if config.production_sessions:
            scheme, bearer = "bearer", request.cookies.get(SESSION_COOKIE, "")
        if auth is not None and scheme.lower() == "bearer" and len(bearer) == 43:
            auth.revoke(bearer)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        if config.production_sessions:
            response.delete_cookie(
                SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
            )
        return response

    @app.get("/v1/auth/session", response_model=SessionStatus)
    def session_status(request: Request, response: Response) -> SessionStatus:
        response.headers["Cache-Control"] = "no-store"
        return SessionStatus(
            production=config.production_sessions,
            role=getattr(request.state, "verified_role", None)
            if config.production_sessions
            else None,
        )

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

    app.add_api_route("/v1/panel-readiness", ready, response_model=Readiness)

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

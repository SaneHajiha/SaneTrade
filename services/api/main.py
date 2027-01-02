from asyncio import timeout
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from re import fullmatch
from sqlite3 import Error as SQLiteError
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from services.api.accounts import router as accounts_router
from services.api.auth import Auth, LoginBody, LoginResult
from services.api.capture_status import CaptureStatus, read_capture_status
from services.api.data_center import (
    ArchiveInventory,
    ChunkPage,
    ResearchCoverage,
    archive_inventory,
    describe_month,
    research_month,
)
from services.api.db import connect
from services.api.managed_auth import SESSION_SECONDS, AccountError, Accounts, Permission
from services.api.notification_center import router as notification_router
from services.api.notification_recipients import router as recipient_router
from services.api.notification_security import record_security, report_suspicious_login
from services.api.probability_readiness import NoProbability, ProbabilityReadiness
from services.api.project_progress import router as project_router
from services.api.research_preview import ResearchPreview, build_preview
from services.api.research_report import EXTENSIONS, Export, export_report
from services.api.settings import Settings
from services.api.sms_admin import router as sms_router
from services.api.sms_mobile import MOBILE_SELF_SERVICE
from services.api.sms_mobile import router as sms_mobile_router
from services.api.sms_signin import SMS_AUTH_PATHS
from services.api.sms_signin import router as sms_signin_router
from services.api.telemetry import (
    OperationsHealth,
    QueueHealth,
    capture_metrics,
    queue_health,
    queue_metrics,
)
from services.api.telemetry import install as install_telemetry
from services.api.workspace import router as workspace_router

PRODUCTION_ORIGIN = "https://trade.sanehajiha.ir"
SESSION_COOKIE = "__Host-sanetrade"
PUBLIC_AUTH = SMS_AUTH_PATHS | frozenset(
    {
        "/v1/auth/login",
        "/v1/auth/session",
        "/v1/auth/logout",
        "/v1/auth/enrollment/start",
        "/v1/auth/enrollment/confirm",
    }
)
MANAGED_READ: dict[str, frozenset[Permission]] = {
    "/v1/panel-readiness": frozenset({"dashboard"}),
    "/v1/research/synthetic-preview": frozenset({"research"}),
    "/v1/research/synthetic-report/html": frozenset({"research"}),
    "/v1/research/synthetic-report/csv": frozenset({"research"}),
    "/v1/research/synthetic-report/json": frozenset({"research"}),
    "/v1/research/synthetic-report/md": frozenset({"research"}),
    "/v1/workspace/signals": frozenset({"scanner"}),
    "/v1/workspace/ai/registry": frozenset({"ai", "ai_execute"}),
    "/v1/data/chunks": frozenset({"data"}),
    "/v1/data/periods": frozenset({"data"}),
    "/v1/research/probability-readiness": frozenset({"research"}),
}
SCOPED_RESEARCH = frozenset(
    {
        "/v1/workspace/strategies",
        "/v1/workspace/runs",
        "/v1/workspace/ai/runs",
    }
)


def _scoped_research(path: str, method: str) -> bool:
    if path in {
        "/v1/data/periods",
        "/v1/workspace/historical-coverage",
        "/v1/workspace/runs/pilot",
    }:
        return method == "GET"
    if path in SCOPED_RESEARCH:
        return method in {"GET", "POST"}
    identifier = r"[a-fA-F0-9-]{36}"
    if method == "GET":
        return (
            fullmatch(
                rf"/v1/workspace/runs/{identifier}/(report/(csv|json|xlsx)|landscape|owner-report|historical-report)",
                path,
            )
            is not None
        )
    return (
        method == "POST"
        and fullmatch(
            rf"/v1/workspace/(runs/{identifier}/(process|cancel|resume)|"
            rf"strategies/{identifier}/(restore|evaluate|replay|experiment|studio))",
            path,
        )
        is not None
    )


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
    role: str | None = None
    managed: bool | None = None
    permissions: frozenset[Permission] | None = None


class SessionRenewal(BaseModel):
    expires_in: int


def require_role(request: Request, allowed: frozenset[str]) -> bool:
    # Only future authentication middleware can set this state.
    role = getattr(request.state, "verified_role", None)
    return isinstance(role, str) and role in allowed


def make_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    if (config.auth_file is None) != (config.auth_counter_file is None):
        raise ValueError("Authentication provisioning requires both private files")
    if (config.production_sessions or config.managed_accounts) and config.auth_file is None:
        raise ValueError("Production session authentication must be provisioned")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = connect(config)
        app.state.auth = (
            Auth(config.auth_file, config.auth_counter_file, production=config.production_sessions)
            if config.auth_file is not None and config.auth_counter_file is not None
            else None
        )
        auth: Auth | None = app.state.auth
        app.state.accounts = (
            Accounts(auth.store, frozenset(auth.identities))
            if config.managed_accounts and auth is not None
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
    app.include_router(accounts_router)
    app.include_router(sms_router)
    app.include_router(sms_mobile_router)
    app.include_router(sms_signin_router)
    app.include_router(project_router)
    requests: dict[str, deque[float]] = defaultdict(deque)

    @app.exception_handler(RequestValidationError)
    async def keep_auth_inputs_private(request: Request, error: RequestValidationError) -> Response:
        if request.url.path.startswith(("/v1/auth/", "/v1/workspace/", "/v1/sms/")):
            code = (
                "invalid_credentials" if request.url.path == "/v1/auth/login" else "invalid_input"
            )
            body = Problem(code=code, correlation_id=request.state.correlation_id)
            return JSONResponse(
                body.model_dump(mode="json"), status_code=422, headers={"Cache-Control": "no-store"}
            )
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(AccountError)
    async def account_error(request: Request, error: AccountError) -> Response:
        code = str(error)
        status = {
            "invalid_credentials": 401,
            "authentication_busy": 429,
            "account_missing": 404,
        }.get(code, 409)
        value = Problem(code=code, correlation_id=request.state.correlation_id)
        return JSONResponse(value.model_dump(mode="json"), status_code=status)

    @app.exception_handler(SQLiteError)
    async def auth_database_error(request: Request, error: SQLiteError) -> Response:
        value = Problem(code="auth_unavailable", correlation_id=request.state.correlation_id)
        return JSONResponse(value.model_dump(mode="json"), status_code=503)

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
            auth: Auth | None = app.state.auth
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
            path = request.url.path
            accounts: Accounts | None = app.state.accounts
            if scheme.lower() == "bearer" and len(bearer) == 43:
                session = auth.session(bearer) if auth is not None else None
                if session is not None:
                    request.state.verified_role = session[1]
                    request.state.verified_subject = session[2]
                elif accounts is not None:
                    try:
                        member = await run_in_threadpool(accounts.principal, bearer)
                    except SQLiteError:
                        return await auth_database_error(request, SQLiteError())
                    if member is not None:
                        request.state.managed_principal = member
                        request.state.managed_token = bearer
                        if request.method == "GET" and member[2] & MANAGED_READ.get(
                            path, frozenset()
                        ):
                            request.state.verified_role = "viewer"
            if (
                path.startswith("/v1/")
                and path not in PUBLIC_AUTH
                and (
                    not require_role(request, frozenset({"viewer"}))
                    if getattr(request.state, "managed_principal", None) is not None
                    else (
                        config.production_sessions
                        and not require_role(request, frozenset({"owner", "operator"}))
                        or config.managed_accounts
                        and getattr(request.state, "verified_role", None) is None
                    )
                )
                and path not in {"/v1/auth/change-password", "/v1/auth/session/renew"}
                and path not in MOBILE_SELF_SERVICE
                and not (
                    getattr(request.state, "managed_principal", None) is not None
                    and _scoped_research(path, request.method)
                )
            ):
                body = Problem(code="forbidden", correlation_id=correlation)
                return JSONResponse(
                    body.model_dump(mode="json"),
                    status_code=403,
                    headers={"Cache-Control": "no-store", "X-Correlation-ID": str(correlation)},
                )
            response = await call_next(request)
        response.headers["X-Correlation-ID"] = str(correlation)
        if request.url.path.startswith(("/v1/workspace/", "/v1/auth/")) or (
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

    @app.get("/v1/research/probability-readiness", response_model=ProbabilityReadiness)
    def probability_readiness() -> ProbabilityReadiness:
        return NoProbability(reason="INSUFFICIENT_VALIDATED_DATA")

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
        request: Request,
        credentials: LoginBody,
        response: Response,
        background_tasks: BackgroundTasks,
    ) -> LoginResult | Response:
        auth: Auth | None = app.state.auth
        accounts: Accounts | None = app.state.accounts
        try:
            if accounts is not None and credentials.login not in accounts.reserved:
                member = accounts.login(
                    credentials.login,
                    credentials.password.get_secret_value(),
                    credentials.code.get_secret_value(),
                )
                result = (
                    LoginResult(access_token=member[0], expires_in=SESSION_SECONDS, role=member[1])
                    if member
                    else None
                )
            else:
                result = auth.login(credentials) if auth is not None else None
        except (OSError, SQLiteError):
            auth, result = None, None
        response.headers["Cache-Control"] = "no-store"
        if result is not None:
            if config.notification_security_events_enabled:
                background_tasks.add_task(record_security, app.state.engine, "SECURITY_LOGIN")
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
        if (
            config.notification_security_events_enabled
            and auth is not None
            and accounts is not None
            and credentials.login not in accounts.reserved
        ):
            background_tasks.add_task(
                report_suspicious_login, app.state.engine, accounts, credentials.login
            )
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
            accounts: Accounts | None = app.state.accounts
            if accounts is not None:
                accounts.logout(bearer)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        if config.production_sessions:
            response.delete_cookie(
                SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
            )
        return response

    @app.get("/v1/auth/session", response_model=SessionStatus, response_model_exclude_unset=True)
    def session_status(request: Request, response: Response) -> SessionStatus:
        response.headers["Cache-Control"] = "no-store"
        principal = getattr(request.state, "managed_principal", None)
        if principal is not None:
            return SessionStatus(
                production=config.production_sessions,
                role=principal[1],
                managed=True,
                permissions=principal[2],
            )
        result = SessionStatus(
            production=config.production_sessions,
            role=getattr(request.state, "verified_role", None)
            if config.production_sessions
            else None,
        )
        if config.managed_accounts:
            return result.model_copy(update={"managed": True})
        return result

    @app.post("/v1/auth/session/renew", response_model=SessionRenewal)
    def renew_session(request: Request, response: Response) -> Response | SessionRenewal:
        accounts: Accounts | None = app.state.accounts
        token = getattr(request.state, "managed_token", None)
        if accounts is None or not isinstance(token, str):
            value = Problem(code="session_expired", correlation_id=request.state.correlation_id)
            return JSONResponse(value.model_dump(mode="json"), status_code=401)
        ttl = accounts.renew_session(token)
        if ttl is None:
            value = Problem(code="session_expired", correlation_id=request.state.correlation_id)
            return JSONResponse(value.model_dump(mode="json"), status_code=401)
        if config.production_sessions:
            response.set_cookie(
                SESSION_COOKIE,
                token,
                max_age=ttl,
                secure=True,
                httponly=True,
                samesite="strict",
                path="/",
            )
        return SessionRenewal(expires_in=ttl)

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

    @app.get("/v1/data/periods", response_model=ArchiveInventory)
    def data_periods(request: Request, response: Response) -> ArchiveInventory | Response:
        principal = getattr(request.state, "managed_principal", None)
        if (
            principal is not None
            and {"historical_research_execute", "backtest_execute"} <= principal[2]
        ):
            response.headers["Cache-Control"] = "no-store"
            return archive_inventory(None, config.owner_research_chart_root)
        if not require_role(request, frozenset({"owner", "operator", "researcher", "viewer"})):
            body = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=403)
        response.headers["Cache-Control"] = "no-store"
        research = (
            config.owner_research_chart_root
            if require_role(request, frozenset({"owner"}))
            else None
        )
        return archive_inventory(config.lake_root, research)

    @app.get("/v1/data/research-catalog", response_model=list[ResearchCoverage])
    def research_catalog(
        request: Request,
        response: Response,
        year: Annotated[int, Query(ge=1970, le=9998)],
        month: Annotated[int, Query(ge=1, le=12)],
    ) -> list[ResearchCoverage] | Response:
        if not require_role(request, frozenset({"owner"})):
            value = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(value.model_dump(mode="json"), status_code=403)
        if config.owner_research_chart_root is None:
            value = Problem(
                code="research_chart_unconfigured", correlation_id=request.state.correlation_id
            )
            return JSONResponse(value.model_dump(mode="json"), status_code=503)
        response.headers["Cache-Control"] = "no-store"
        return research_month(config.owner_research_chart_root, year, month)

    @app.get("/metrics", responses={403: {"model": Problem}, 503: {"model": Problem}})
    def metrics(request: Request) -> Response:
        if not authorized(request):
            body = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(body.model_dump(mode="json"), status_code=403)
        engine = app.state.engine
        if engine is not None:
            try:
                with engine.connect() as conn:
                    capture = read_capture_status(config.capture_status_file)
                    return Response(
                        queue_metrics(conn) + capture_metrics(capture),
                        media_type="text/plain",
                        headers={"Cache-Control": "no-store"},
                    )
            except SQLAlchemyError:
                pass
        body = Problem(code="metrics_unavailable", correlation_id=request.state.correlation_id)
        return JSONResponse(body.model_dump(mode="json"), status_code=503)

    @app.get("/v1/operations/health", response_model=OperationsHealth)
    def operations_health(
        request: Request,
        response: Response,
        allowed: Annotated[bool, Depends(authorized)],
    ) -> OperationsHealth | Response:
        if not allowed:
            data = Problem(code="forbidden", correlation_id=request.state.correlation_id)
            return JSONResponse(data.model_dump(mode="json"), status_code=403)
        queue: QueueHealth | None = None
        engine = app.state.engine
        if engine is not None:
            try:
                with engine.connect() as conn:
                    queue = queue_health(conn)
            except SQLAlchemyError:
                pass
        response.headers["Cache-Control"] = "no-store"
        return OperationsHealth(
            queue=queue,
            queue_status="available" if queue is not None else "unavailable",
            capture=read_capture_status(config.capture_status_file),
        )

    if config.static_dir is not None:
        index = config.static_dir / "index.html"
        auth_page_headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

        def signed_in(request: Request) -> bool:
            return (
                getattr(request.state, "verified_subject", None) is not None
                or getattr(request.state, "managed_principal", None) is not None
            )

        @app.get("/entry", include_in_schema=False)
        def entry(request: Request) -> Response:
            target = "/panel" if signed_in(request) else "/login"
            return RedirectResponse(target, status_code=302, headers=auth_page_headers)

        @app.get("/login", include_in_schema=False)
        def login_page(request: Request) -> Response:
            if config.production_sessions and signed_in(request):
                return RedirectResponse("/panel", status_code=302, headers=auth_page_headers)
            return FileResponse(index, headers=auth_page_headers)

        @app.get("/panel", include_in_schema=False)
        def panel_page(request: Request) -> Response:
            if config.production_sessions and not signed_in(request):
                return RedirectResponse("/login", status_code=302, headers=auth_page_headers)
            return FileResponse(index, headers=auth_page_headers)

        @app.get("/activate", include_in_schema=False)
        def activate_page() -> Response:
            return FileResponse(index, headers=auth_page_headers)

        app.mount("/", StaticFiles(directory=config.static_dir, html=True), name="panel")
    install_telemetry(app)
    return app


app = make_app()

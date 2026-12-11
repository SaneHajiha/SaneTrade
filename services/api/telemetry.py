"""Local service telemetry with bounded attributes and no external exporter."""

import json
import logging
from time import perf_counter

from fastapi import FastAPI, Request
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import SpanKind
from sqlalchemy import Connection, text
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response
from starlette.routing import BaseRoute

log = logging.getLogger("uvicorn.error")


def install(app: FastAPI) -> None:
    tracer = TracerProvider(shutdown_on_exit=False).get_tracer("sanetrade.http")

    @app.middleware("http")
    async def trace_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = perf_counter()
        status = 500
        with tracer.start_as_current_span(
            "http.request",
            kind=SpanKind.SERVER,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            trace_id = f"{span.get_span_context().trace_id:032x}"
            try:
                response = await call_next(request)
                status = response.status_code
                response.headers["X-Trace-ID"] = trace_id
                return response
            finally:
                registered = request.scope.get("route")
                route = (
                    getattr(registered, "path", "unmatched")
                    if isinstance(registered, BaseRoute)
                    else "unmatched"
                )
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                log.info(
                    json.dumps(
                        {
                            "event": "http.request",
                            "trace_id": trace_id,
                            "route": route,
                            "correlation_id": str(getattr(request.state, "correlation_id", "")),
                            "status": status,
                            "duration_ms": round((perf_counter() - started) * 1000, 3),
                        },
                        separators=(",", ":"),
                    )
                )


def queue_metrics(conn: Connection) -> str:
    row = conn.execute(
        text("""
        SELECT COUNT(*) AS pending,
               COALESCE(EXTRACT(EPOCH FROM (clock_timestamp() - MIN(created_at))), 0)
                  AS oldest_age
        FROM outbox
        WHERE delivered_at IS NULL AND dead_at IS NULL AND available_at <= clock_timestamp()
    """)
    ).one()
    return (
        "# TYPE sanetrade_queue_due gauge\n"
        f"sanetrade_queue_due {int(row.pending)}\n"
        "# TYPE sanetrade_queue_oldest_due_age_seconds gauge\n"
        f"sanetrade_queue_oldest_due_age_seconds {max(0.0, float(row.oldest_age)):.6f}\n"
    )

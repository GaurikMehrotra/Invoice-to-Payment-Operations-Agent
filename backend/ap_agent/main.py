"""FastAPI application: routers, correlation ids, one error envelope, health and Prometheus metrics.

Run: uvicorn ap_agent.main:app --port 8000
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
import time
import uuid

import integration_core
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from integration_core import AccessDenied, set_correlation_id
from integration_core.observability import configure_json_logging
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import get_settings
from .db import engine
from .errors import DomainError
from .routers import auth, invoices, ops, org, procurement, workqueues

# Project 1 contract: fail fast on an incompatible shared core.
if integration_core.API_VERSION != "1":
    raise RuntimeError(f"integration-core API_VERSION {integration_core.API_VERSION!r} is not supported (need '1')")

settings = get_settings()
configure_json_logging(level=settings.log_level)
log = logging.getLogger("ap_agent.api")

HTTP_REQUESTS = Counter("ap_http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram("ap_http_request_seconds", "HTTP request latency", ["method", "route"])
_CID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """With AP_RUN_WORKER_IN_API=true the queue worker runs inside this process (one free-tier web service). Jobs are
    durable in PostgreSQL, so a host that sleeps the service only delays them; they resume on the next request."""
    task, stop = None, None
    if settings.run_worker_in_api:
        from . import worker

        stop = asyncio.Event()
        task = asyncio.create_task(worker.run_loop(stop), name="in-process-worker")
    try:
        yield
    finally:
        if task is not None:
            stop.set()
            try:
                await asyncio.wait_for(task, timeout=30)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()


app = FastAPI(title="Invoice-to-Payment Operations Agent", version="0.1.0", lifespan=lifespan,
              description="Accounts-payable operations with human approval. Payments are SIMULATED — no money moves.")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Correlation-Id"])


@app.middleware("http")
async def correlation_and_metrics(request: Request, call_next):
    incoming = request.headers.get("x-correlation-id", "")
    cid = incoming if _CID.match(incoming) else uuid.uuid4().hex
    request.state.correlation_id = cid
    token = set_correlation_id(cid)
    t0 = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Correlation-Id"] = cid
        if settings.run_worker_in_api and request.method in ("POST", "PUT", "PATCH", "DELETE") and status < 400:
            from . import worker

            worker.wake()
        return response
    finally:
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
        HTTP_LATENCY.labels(request.method, path).observe(time.perf_counter() - t0)
        token.var.reset(token)


def _envelope(request: Request, status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {
        "code": code, "message": message, "details": details or {},
        "correlation_id": getattr(request.state, "correlation_id", None)}})


@app.exception_handler(DomainError)
async def _domain(request: Request, exc: DomainError):
    return _envelope(request, exc.status_code, exc.code, exc.message, exc.details)


@app.exception_handler(AccessDenied)
async def _denied(request: Request, exc: AccessDenied):
    return _envelope(request, 403, "forbidden", "permission denied")


@app.exception_handler(StarletteHTTPException)
async def _http(request: Request, exc: StarletteHTTPException):
    return _envelope(request, exc.status_code, {401: "unauthenticated", 403: "forbidden", 404: "not_found"}.get(
        exc.status_code, "http_error"), str(exc.detail))


@app.exception_handler(RequestValidationError)
async def _validation(request: Request, exc: RequestValidationError):
    errs = [{"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    return _envelope(request, 422, "invalid_input", "request validation failed", {"errors": errs})


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    log.exception("unhandled error")  # details stay in the (redacted) server log, never in the response
    return _envelope(request, 500, "internal_error", "unexpected server error")


@app.get("/healthz", tags=["health"])
async def healthz():
    return {"status": "ok"}


@app.get("/readyz", tags=["health"])
async def readyz():
    checks = {}
    try:
        async with engine.connect() as c:
            su, bypass = (await c.execute(text(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
        # Tenant isolation relies on row-level security: a runtime role that can bypass it is a misconfiguration.
        checks["database"] = "ok" if not (su or bypass) else "unsafe: runtime role is superuser or BYPASSRLS"
    except Exception as e:  # noqa: BLE001
        checks["database"] = f"error: {type(e).__name__}"
    if settings.redis_url:
        try:
            import redis.asyncio as aioredis
            r = aioredis.from_url(settings.redis_url, socket_timeout=1)
            await r.ping()
            await r.aclose()
            checks["redis"] = "ok"
        except Exception as e:  # noqa: BLE001
            checks["redis"] = f"degraded: {type(e).__name__} (rate limits fall back to the database)"
    checks["integration_core_api"] = integration_core.API_VERSION
    ok = checks["database"] == "ok"
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "not_ready", **checks})


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


for r in (auth.router, org.router, invoices.router, workqueues.router, procurement.router, procurement.public,
          ops.router):
    app.include_router(r)

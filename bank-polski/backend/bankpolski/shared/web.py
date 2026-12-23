"""HTTP layer shared by all services: application factory, error translation, security headers, metrics, access audit."""
import logging
import time
import uuid
from decimal import Decimal

import psycopg
from fastapi import FastAPI, Request
from fastapi.encoders import ENCODERS_BY_TYPE
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from .config import settings
from .db import Db, transaction
from .errors import DomainError, from_database

ENCODERS_BY_TYPE[Decimal] = str  # money is sent as decimal strings, never as binary floats

log = logging.getLogger("bankpolski")
REQUESTS = Counter("bp_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("bp_http_request_seconds", "HTTP latency", ["route"])


def _locale(request: Request) -> str:
    user = getattr(request.state, "user", None)
    header = request.headers.get("accept-language", "").lower()
    if header.startswith(("en", "pl")):
        return header[:2]
    return user.locale if user else "pl"


def _problem(request: Request, err: DomainError) -> JSONResponse:
    from fastapi.encoders import jsonable_encoder
    return JSONResponse(status_code=err.status, content={
        "code": err.code, "message": err.message(_locale(request)), "details": jsonable_encoder(err.details),
        "request_id": getattr(request.state, "request_id", None)})


def create_app(title: str, routers) -> FastAPI:
    app = FastAPI(title=f"Bank Polski · {title}", version="1.0.0", docs_url=None if settings().is_production else "/docs", redoc_url=None,
                  openapi_url=None if settings().is_production else "/openapi.json")
    app.add_middleware(CORSMiddleware, allow_origins=settings().cors_origins.split(","), allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "Accept-Language"])

    @app.middleware("http")
    async def envelope(request: Request, call_next):
        request.state.request_id = str(uuid.uuid4())
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:  # last resort: never leak internals to the caller
            log.exception("unhandled error, request %s", request.state.request_id)
            response = _problem(request, DomainError("INTERNAL"))
        route = getattr(request.scope.get("route"), "path", "unmatched")
        REQUESTS.labels(request.method, route, response.status_code).inc()
        LATENCY.labels(route).observe(time.perf_counter() - started)
        user = getattr(request.state, "user", None)
        log.info("%s %s %s user=%s %.1fms id=%s", request.method, request.url.path, response.status_code,
                 user.username if user else "-", (time.perf_counter() - started) * 1000, request.state.request_id)
        response.headers.update({
            "X-Request-ID": request.state.request_id, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
            "Strict-Transport-Security": "max-age=63072000; includeSubDomains"})
        return response

    @app.exception_handler(DomainError)
    def domain_error(request: Request, exc: DomainError):
        # Refused operations are part of the audit trail too.
        if exc.status in (403, 409) and request.method != "GET" and getattr(request.state, "user", None):
            with transaction(request.state.user, "gateway", request.state.request_id) as db:
                db.audit("request.refused", "route", request.url.path, method=request.method, code=exc.code)
        return _problem(request, exc)

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, exc: RequestValidationError):
        fields = [{"field": ".".join(str(p) for p in e["loc"][1:]), "type": e["type"], "message": e["msg"]} for e in exc.errors()]
        return _problem(request, DomainError("VALIDATION", fields=fields))

    @app.exception_handler(psycopg.Error)
    def database_error(request: Request, exc: psycopg.Error):
        err = from_database(exc)
        if err is None:
            log.error("database error, request %s: %s", request.state.request_id, exc)
            err = DomainError("INTERNAL")
            return _problem(request, err)
        return domain_error(request, err)

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready():
        with transaction() as db:
            return {"status": "ok", "business_date": db.val("SELECT business_date FROM core.system_state")}

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    for router in routers:
        app.include_router(router, prefix="/api/v1")
    return app


class Where:
    """Collects optional filters: w.add("a.status = %s", status) is ignored when the value is empty."""

    def __init__(self, *fixed: str):
        self.parts, self.params = list(fixed), []

    def add(self, clause: str, value):
        if value not in (None, ""):
            self.parts.append(clause)
            self.params += [value] * clause.replace("%%", "").count("%s")
        return self

    @property
    def sql(self) -> str:
        return " WHERE " + " AND ".join(self.parts) if self.parts else ""


def page(db: Db, select: str, frm: str, where: Where, order: str, limit: int, offset: int) -> dict:
    total = db.val(f"SELECT count(*) FROM {frm}{where.sql}", where.params)
    items = db.all(f"SELECT {select} FROM {frm}{where.sql} ORDER BY {order} LIMIT %s OFFSET %s", [*where.params, min(limit, 500), offset])
    return {"items": items, "total": total}

"""POLSKI FREIGHT API."""

import json
import logging
import time
import uuid

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import text

from backend.admin.router import router as admin
from backend.analytics.dashboard import router as dashboard
from backend.analytics.router import router as analytics
from backend.api.realtime import router as realtime
from backend.authentication.router import router as authentication
from backend.companies.router import router as companies
from backend.core import events
from backend.core.config import ROOT, settings
from backend.core.db import engine
from backend.core.errors import ApiError, error_response
from backend.drivers.router import router as drivers
from backend.finance.router import router as finance
from backend.fleet.router import router as fleet
from backend.freight.router import router as freight
from backend.matching.router import router as matching
from backend.pricing.router import router as pricing
from backend.shipments.router import router as shipments
from backend.warehouses.router import router as warehouses

logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs full URLs, including identifiers
log = logging.getLogger("polski_freight")
REQUESTS = Counter("pf_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("pf_request_seconds", "HTTP request duration", ["route"])
TRACKING = ROOT / "backend" / "api" / "tracking"

app = FastAPI(
    title="POLSKI FREIGHT API",
    version="1.0.0",
    description="Polski transport. Europejski zasięg. / Polish logistics. European reach.",
)
if settings().cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=settings().cors_origins, allow_methods=["*"], allow_headers=["*"])
for router in (
    authentication,
    companies,
    freight,
    matching,
    pricing,
    shipments,
    fleet,
    drivers,
    warehouses,
    finance,
    analytics,
    dashboard,
    admin,
):
    app.include_router(router, prefix="/api/v1")
app.include_router(realtime)


@app.middleware("http")
async def observe(request: Request, call_next):
    started, request_id = time.perf_counter(), uuid.uuid4().hex[:12]
    try:
        response = await call_next(request)
    except Exception:
        log.exception(json.dumps({"request_id": request_id, "path": request.url.path, "error": "unhandled"}))
        response = error_response(request, 500, "internal_error", {"request_id": request_id})
    route = getattr(request.scope.get("route"), "path", "unmatched")
    elapsed = time.perf_counter() - started
    REQUESTS.labels(request.method, route, response.status_code).inc()
    LATENCY.labels(route).observe(elapsed)
    # The route template, not the URL: references and identifiers stay out of the logs.
    log.info(
        json.dumps(
            {
                "request_id": request_id,
                "method": request.method,
                "route": route,
                "status": response.status_code,
                "ms": round(elapsed * 1000, 1),
            }
        )
    )
    response.headers["X-Request-Id"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if settings().environment == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.exception_handler(ApiError)
def api_error(request: Request, error: ApiError) -> JSONResponse:
    return error_response(request, error.status, error.code, error.detail)


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    # Field and reason only; echoing input could repeat a password.
    problems = [{"field": ".".join(str(p) for p in e["loc"][1:]), "problem": e["msg"]} for e in error.errors()]
    return error_response(request, 422, "validation_error", problems)


@app.get("/health", tags=["operations"])
def health() -> JSONResponse:
    def check(probe) -> bool:
        try:
            probe()
            return True
        except Exception:
            return False

    def database():
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    parts = {
        "database": check(database),
        "redis": check(events.client.ping),
        "matching_engine": check(
            lambda: httpx.get(settings().matching_engine_url + "/health", timeout=2).raise_for_status()
        ),
        "route_engine": check(lambda: httpx.get(settings().route_engine_url + "/health", timeout=2).raise_for_status()),
    }
    return JSONResponse(
        {"status": "ok" if all(parts.values()) else "degraded", "parts": parts}, 200 if parts["database"] else 503
    )


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/track", include_in_schema=False)
def tracking_page() -> FileResponse:
    tiles = " " + "/".join(settings().map_tile_url.split("/")[:3]) if settings().map_tile_url else ""
    return FileResponse(
        TRACKING / "index.html",
        headers={
            "Content-Security-Policy": (
                f"default-src 'self'; img-src 'self' data: blob:{tiles}; connect-src 'self'{tiles}; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
                "frame-ancestors 'none'; base-uri 'none'"
            )
        },
    )


@app.get("/track/config.json", include_in_schema=False)
def tracking_config() -> dict[str, str]:
    return {"tiles": settings().map_tile_url, "attribution": settings().map_tile_attribution}


app.mount("/track/static", StaticFiles(directory=TRACKING), name="tracking")

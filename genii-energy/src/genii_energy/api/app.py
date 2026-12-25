"""The web application: routes, headers, errors and the built pages."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text

from genii_energy import __version__
from genii_energy.api import admin, auth, chat, control, data, live, models, runs
from genii_energy.api.deps import COOKIE
from genii_energy.config import Settings, settings
from genii_energy.connectors import ConnectorError
from genii_energy.db.base import Database
from genii_energy.db.migrate import upgrade
from genii_energy.db.repository import Conflict, NotFound
from genii_energy.jobs.runner import Runner
from genii_energy.model.system import ModelError
from genii_energy.studies.core import StudyError, load_engines

log = logging.getLogger("genii_energy")
MAX_BODY = 32 * 1024 * 1024
POLICY = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' ws: wss:; worker-src 'self' blob:; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
PAGES = Path(__file__).resolve().parent.parent / "web"

DESCRIPTION = """
Energy systems modelling, engineering and operations analysis.

Sign in with `POST /api/auth/login`. With `"token": true` the answer holds a bearer token for scripts; without it the
session is a cookie. Quantities are in the unit that the schema of each field gives. Studies run in the background:
`POST /api/runs` gives an identifier, and `GET /api/runs/{id}` has the result when `state` is `done`.

Nothing here can operate equipment or trade. Simulated, historical, replayed and live values are marked as such.
"""


def create_app(config: Settings | None = None) -> FastAPI:
    config = config or settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        app.state.db.engine.dispose()

    app = FastAPI(title="GENII Energy", version=__version__, description=DESCRIPTION, lifespan=lifespan, docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    config.key()
    db = Database(config.database)
    upgrade(db)
    load_engines()
    app.state.settings, app.state.db = config, db
    app.state.runner, app.state.hub = Runner(db, config), live.Hub(db)

    for r in (auth, models, runs, chat, control, data, admin):
        app.include_router(r.router, prefix="/api")
    app.include_router(live.router, prefix="/api")

    @app.get("/api/health", tags=["Administration"])
    def health() -> dict[str, Any]:
        with db.session() as s:
            s.execute(text("SELECT 1"))
        return {"ok": True, "version": __version__}

    app.add_api_route("/api/health", health, methods=["HEAD"], include_in_schema=False)  # Monitors often ask this way.

    _errors(app)
    _middleware(app, config)
    _pages(app)
    return app


def _errors(app: FastAPI) -> None:
    def answer(status: int, code: str) -> Callable[[Request, Any], Awaitable[JSONResponse]]:
        async def handler(_: Request, e: Exception) -> JSONResponse:
            detail: dict[str, Any] = {"code": code, "message": str(e)}
            if isinstance(e, ModelError):
                detail["problems"] = e.problems
            return JSONResponse({"detail": detail}, status)

        return handler

    for kind, status, code in ((NotFound, 404, "not_found"), (Conflict, 409, "conflict"), (ModelError, 422, "model"), (StudyError, 422, "study"), (ConnectorError, 502, "connector"), (PermissionError, 403, "refused"), (ValueError, 422, "value")):
        app.add_exception_handler(kind, answer(status, code))

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError) -> JSONResponse:
        problems = [{"field": ".".join(str(x) for x in p["loc"][1:]), "message": p["msg"]} for p in e.errors()]
        return JSONResponse({"detail": {"code": "invalid", "message": "; ".join(f"{p['field']}: {p['message']}" if p["field"] else p["message"] for p in problems[:4]), "problems": jsonable_encoder(problems)}}, 422)


def _middleware(app: FastAPI, config: Settings) -> None:
    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        length = request.headers.get("content-length")
        writes = request.method not in ("GET", "HEAD", "OPTIONS")
        if writes and ((length is None and "transfer-encoding" in request.headers) or (length and length.isdigit() and int(length) > MAX_BODY)):
            return JSONResponse({"detail": {"code": "too_large", "message": f"At most {MAX_BODY // 2**20} MB, with a stated length"}}, 413)
        # Another site must not be able to use the cookie of this one.
        origin = request.headers.get("origin")
        if writes and origin and COOKIE in request.cookies and urlsplit(origin).netloc != request.headers.get("host") and origin not in config.cors_origins:
            return JSONResponse({"detail": {"code": "origin", "message": "This request comes from another site"}}, 403)
        response = await call_next(request)
        h = response.headers
        h.setdefault("Content-Security-Policy", POLICY if request.url.path != "/api/docs" else POLICY.replace("script-src 'self'", "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net").replace("style-src 'self'", "style-src 'self' https://cdn.jsdelivr.net").replace("img-src 'self'", "img-src 'self' https://fastapi.tiangolo.com"))
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if config.cookies_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        return response

    app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=5)
    if config.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
    if config.trusted_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.trusted_hosts)


def _pages(app: FastAPI) -> None:
    """The built frontend. Unknown paths give its first page, which knows the routes."""

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def page(path: str) -> Response:
        if path.startswith("api/"):
            return JSONResponse({"detail": {"code": "not_found", "message": "There is no such address"}}, 404)
        file = (PAGES / path).resolve()
        if path and file.is_file() and file.is_relative_to(PAGES):
            forever = path.startswith("assets/")
            return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if forever else "no-cache"})
        if (PAGES / "index.html").is_file():
            return FileResponse(PAGES / "index.html", headers={"Cache-Control": "no-cache"})
        return JSONResponse({"detail": {"code": "no_pages", "message": "The pages are not built. Run: cd frontend && npm install && npm run build. The API is described at /api/docs"}}, 404)

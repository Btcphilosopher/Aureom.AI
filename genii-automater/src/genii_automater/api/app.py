"""The web application: API, live updates and the control centre."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException

from ..config import Settings
from ..core.dispatch import CeleryDispatcher, LocalDispatcher
from ..core.errors import GeniiError
from ..core.orchestrator import Orchestrator
from ..core.planner import Planner
from ..core.runtime import Runtime
from ..process_intelligence.recommendations import ProcessIntelligence
from ..workflows.engine import Engine
from ..workflows.scheduler import Scheduler
from .authentication import Authentication
from .routes import api, public

log = logging.getLogger("genii.api")

STATUS = {
    "not_found": 404, "permission_denied": 403, "conflict": 409, "duplicate_operation": 409, "outcome_unknown": 409, "human_intervention_required": 409,
    "validation_failed": 422, "planning_failed": 422, "verification_failed": 422, "not_configured": 409, "unauthenticated": 401, "too_many_attempts": 429,
    "transient": 503, "timeout": 504,
}  # fmt: skip

PAGE_POLICY = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:; "
    "frame-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def frontend_dir(settings: Settings) -> Path | None:
    """The built control centre: configured, inside the package, or next to it in a source checkout."""
    here = Path(__file__).resolve()
    for d in (settings.frontend_dir, here.parents[1] / "static", here.parents[3] / "frontend" / "dist"):
        if d and (d / "index.html").is_file():
            return d.resolve()
    return None


def _error(status: int, code: str, message: str, detail: Any = None) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if detail:
        body["error"]["detail"] = detail
    return JSONResponse(body, status_code=status)


def create_app(settings: Settings | None = None, *, runtime: Runtime | None = None) -> FastAPI:
    """``runtime`` lets tests and the demonstrations share one that is already set up."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt = runtime or Runtime(settings)
        if runtime is None:
            rt.db.migrate(automatic=rt.settings.env == "local")
        local = rt.settings.queue_backend == "local"
        dispatcher: LocalDispatcher | CeleryDispatcher = LocalDispatcher(Engine(rt)) if local else CeleryDispatcher(rt)
        if isinstance(dispatcher, LocalDispatcher):
            dispatcher.bind()
        orc = Orchestrator(rt, dispatcher)
        scheduler = Scheduler(rt, orc)
        app.state.rt, app.state.orc, app.state.dispatcher = rt, orc, dispatcher
        app.state.auth, app.state.planner, app.state.process = (
            Authentication(rt),
            Planner(rt),
            ProcessIntelligence(rt, orc),
        )
        if app.state.auth.setup_required():
            _announce_setup(rt.settings, app.state.auth.setup_code)
        scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            if isinstance(dispatcher, LocalDispatcher):
                await dispatcher.stop()
            if runtime is None:
                await rt.close()

    app = FastAPI(
        title="GENII AUTOMATER", version="0.1.0", lifespan=lifespan, docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json",
        description="Autonomous office automation, workflow intelligence and RPA with human-controlled execution.",
    )  # fmt: skip
    config = settings or (runtime.settings if runtime else Settings())
    if config.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["authorization", "content-type", "x-genii"])  # fmt: skip

    @app.middleware("http")
    async def headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path != "/api/docs":  # the interactive documentation loads its scripts from a public host
            response.headers.setdefault("Content-Security-Policy", PAGE_POLICY)
        return response

    @app.exception_handler(GeniiError)
    async def known(_: Request, exc: GeniiError) -> JSONResponse:
        return _error(STATUS.get(exc.code, 400), exc.code, exc.message, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def malformed(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [{"field": ".".join(str(x) for x in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return _error(
            422,
            "validation_failed",
            "; ".join(f"{p['field']}: {p['message']}" for p in problems),
            {"problems": problems},
        )

    @app.exception_handler(HTTPException)
    async def http(_: Request, exc: HTTPException) -> JSONResponse:
        return _error(exc.status_code, "not_found" if exc.status_code == 404 else "error", str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error("%s %s failed", request.method, request.url.path, exc_info=exc)
        return _error(500, "internal_error", "something went wrong on the server; its log has the details")

    app.include_router(public)
    app.include_router(api)
    _serve_pages(app, config)
    return app


def _serve_pages(app: FastAPI, settings: Settings) -> None:
    root = frontend_dir(settings)

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> Response:
        if path.startswith("api/"):
            raise HTTPException(404, "no such address")
        if root is None:
            return HTMLResponse(_NOT_BUILT, status_code=503)
        target = (root / path).resolve()
        if path and target.is_file() and root in target.parents:
            fixed = path.startswith("assets/")  # built files carry a hash of their content in their name
            return FileResponse(
                target, headers={"Cache-Control": "public, max-age=31536000, immutable" if fixed else "no-cache"}
            )
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})


def _announce_setup(settings: Settings, code: str) -> None:
    host = "localhost" if settings.api_host in ("0.0.0.0", "127.0.0.1", "::") else settings.api_host  # noqa: S104
    print(f"\n  Set up this installation: http://{host}:{settings.api_port}/#setup={code}\n", flush=True)


_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>GENII AUTOMATER</title>
<body style="font:16px/1.6 system-ui;max-width:40rem;margin:4rem auto;padding:0 1rem">
<h1>The control centre has not been built</h1><p>The API is running at <a href="/api/docs">/api/docs</a>.
To build the interface, run this once in the project folder:</p><pre>cd frontend &amp;&amp; npm ci &amp;&amp; npm run build</pre>"""

"""Application factory and composition root.

This is the only place that wires modules together (routers, search providers, hooks, background tasks).
Run with: ``uvicorn nexus.main:app``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexus.core import context
from nexus.core.config import get_settings
from nexus.core.db import register_post_transaction_hook
from nexus.core.errors import install_error_handlers
from nexus.modules.crm import service as crm_service
from nexus.modules.crm.router import router as crm_router
from nexus.modules.dashboard.router import router as dashboard_router
from nexus.modules.deal import service as deal_service
from nexus.modules.deal.router import router as deal_router
from nexus.platform import router_system
from nexus.platform.audit import service as audit
from nexus.platform.audit.router import router as audit_router
from nexus.platform.events.service import run_dispatcher
from nexus.platform.iam import service as iam_service
from nexus.platform.iam.router import directory_router
from nexus.platform.iam.router import router as auth_router
from nexus.platform.iam.router_admin import router as admin_router
from nexus.platform.notifications.router import router as notifications_router
from nexus.platform.search import service as search
from nexus.platform.workflow import service as workflow_service
from nexus.platform.workflow.router import router as approvals_router
from nexus.realtime import hub
from nexus.realtime import router as realtime_router

log = logging.getLogger("nexus")

SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
}


class RequestContextMiddleware:
    """Pure ASGI middleware: request id, client address, security headers, request-scoped context."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        request_id = headers.get(b"x-request-id", b"").decode(errors="ignore")[:32] or uuid.uuid4().hex[:16]
        ip = scope.get("client")[0] if scope.get("client") else None
        if get_settings().trust_forwarded_for and (xff := headers.get(b"x-forwarded-for")):
            ip = xff.decode(errors="ignore").split(",")[0].strip()[:64]
        ctx = context.RequestContext(request_id=request_id, ip=ip,
                                     user_agent=headers.get(b"user-agent", b"").decode(errors="ignore")[:255])
        scope.setdefault("state", {})["request_id"] = request_id
        token = context.set_current(ctx)
        is_api = scope.get("path", "").startswith("/api/")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["x-request-id"] = request_id
                for k, v in SECURITY_HEADERS.items():
                    h[k.decode()] = v.decode()
                if is_api:
                    h["cache-control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            context.reset(token)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    s = get_settings()
    hub.attach(asyncio.get_running_loop())
    stop = asyncio.Event()
    task = asyncio.create_task(run_dispatcher(stop, s.outbox_poll_seconds)) if s.run_background_tasks else None
    log.info("Barclays Nexus API started (environment=%s, data_mode=%s)", s.environment, s.data_mode)
    try:
        yield
    finally:
        stop.set()
        if task:
            await task


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title=f"{s.app_name} API",
        version=s.version,
        description=(
            "Derivatives transaction operating system. Every endpoint requires an authenticated session and a "
            "declared permission; data-level policies further restrict what is returned. Errors use RFC 7807 "
            "problem documents with a stable `code`.\n\n**Data mode: SYNTHETIC.** All records are fictional."
        ),
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
    )
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    for r in (router_system.router, auth_router, directory_router, admin_router, audit_router, approvals_router, notifications_router,
              crm_router, deal_router, dashboard_router, realtime_router):
        app.include_router(r)

    search.register("client", crm_service.search_provider, permission="client.read")
    search.register("transaction", deal_service.search_provider, permission="transaction.read")
    search.register("approval", workflow_service.search_provider, permission="approval.read")
    search.register("user", iam_service.search_provider, permission="admin.users.read")
    register_post_transaction_hook(audit.flush_failure_audits)
    return app


app = create_app()

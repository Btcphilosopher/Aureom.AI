"""Request-scoped context (request id, client address, authenticated actor).

Set by the ASGI middleware for each HTTP/WebSocket request; read by the audit service so callers do not
have to thread request metadata through every function.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Actor:
    """The authenticated principal performing an operation."""

    user_id: uuid.UUID
    username: str
    full_name: str
    session_id: uuid.UUID | None
    permissions: frozenset[str]
    roles: frozenset[str]
    desk_id: uuid.UUID | None
    region: str | None

    def has(self, permission: str) -> bool:
        return permission in self.permissions


@dataclass
class RequestContext:
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    ip: str | None = None
    user_agent: str | None = None
    actor: Actor | None = None
    # Audit entries for denied/failed operations, written after the request transaction rolls back.
    pending_failure_audits: list[dict[str, Any]] = field(default_factory=list)


_ctx: ContextVar[RequestContext | None] = ContextVar("nexus_request_ctx", default=None)


def current() -> RequestContext | None:
    return _ctx.get()


def set_current(ctx: RequestContext | None):  # returns a token for reset
    return _ctx.set(ctx)


def reset(token) -> None:  # type: ignore[no-untyped-def]
    _ctx.reset(token)

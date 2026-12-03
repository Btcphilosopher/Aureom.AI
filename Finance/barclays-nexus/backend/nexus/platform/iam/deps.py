"""FastAPI dependencies for authentication and authorisation.

Every router endpoint (except login and health) depends on ``require(...)`` or ``current_actor``.

Browser requests authenticate with the httpOnly session cookie and must send the CSRF header on
state-changing methods. API clients send ``Authorization: Bearer <token>`` and are not subject to CSRF.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from nexus.core import context
from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.core.errors import Forbidden, Unauthenticated
from nexus.platform.audit import service as audit
from nexus.platform.iam import service as iam
from nexus.platform.iam.models import User, UserSession

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class AuthContext:
    actor: Actor
    session: UserSession
    user: User


def extract_token(request: Request) -> tuple[str | None, bool]:
    """Return (token, came_from_cookie)."""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None, False
    cookie = request.cookies.get(get_settings().session_cookie_name)
    return (cookie, True) if cookie else (None, False)


def _authenticate(request: Request, db: Session, *, allow_mfa_pending: bool) -> AuthContext:
    s = get_settings()
    token, via_cookie = extract_token(request)
    if not token:
        raise Unauthenticated("Authentication required")
    session, user = iam.resolve_session(db, token)

    if via_cookie and request.method not in SAFE_METHODS:
        sent = request.headers.get(s.csrf_header_name, "")
        if not sent or not hmac.compare_digest(sent, iam.csrf_token_for(session)):
            raise Forbidden("Missing or invalid CSRF token", code="CSRF_FAILED")

    actor = iam.build_actor(db, user, session)
    if not allow_mfa_pending:
        if user.mfa_enabled and not session.mfa_verified:
            raise Unauthenticated("Multi-factor verification required", code="MFA_REQUIRED")
        if s.mfa_enforced and not user.mfa_enabled:
            raise Forbidden("Multi-factor authentication must be enrolled", code="MFA_ENROLMENT_REQUIRED")

    ctx = context.current()
    if ctx is not None:
        ctx.actor = actor
    return AuthContext(actor, session, user)


def auth_context(request: Request, db: Session = Depends(get_db)) -> AuthContext:
    return _authenticate(request, db, allow_mfa_pending=False)


def auth_context_mfa_pending(request: Request, db: Session = Depends(get_db)) -> AuthContext:
    """For MFA verification/enrolment endpoints, which must work before MFA is satisfied."""
    return _authenticate(request, db, allow_mfa_pending=True)


def current_actor(auth: AuthContext = Depends(auth_context)) -> Actor:
    return auth.actor


def require(*permissions: str, any_of: bool = False) -> Callable[..., Actor]:
    """Dependency factory: the caller must hold all (or, with ``any_of``, at least one) of ``permissions``."""

    def _dep(request: Request, actor: Actor = Depends(current_actor)) -> Actor:
        held = [p for p in permissions if actor.has(p)]
        ok = bool(held) if any_of else len(held) == len(permissions)
        if not ok:
            audit.record_failure(
                action="access.denied", resource_type="endpoint", resource_ref=f"{request.method} {request.url.path}"[:64],
                actor=actor, details={"required": list(permissions), "any_of": any_of},
            )
            raise Forbidden(f"Requires permission: {' or '.join(permissions) if any_of else ', '.join(permissions)}",
                            code="PERMISSION_DENIED", extra={"required": list(permissions)})
        return actor

    return _dep


def deny(actor: Actor, *, action: str, resource_type: str, resource_ref: str | None, message: str, code: str = "FORBIDDEN") -> Forbidden:
    """Audit a data-level (ABAC) denial and return the exception to raise."""
    audit.record_failure(action=action, resource_type=resource_type, resource_ref=resource_ref, actor=actor,
                         details={"reason": code})
    return Forbidden(message, code=code)

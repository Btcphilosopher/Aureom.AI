from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app import models as m
from app.core.config import get_settings
from app.core.db import get_db
from app.security.access import Principal, build_principal
from app.security.tokens import decode

_bearer = HTTPBearer(auto_error=False)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Principal:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = decode(creds.credentials, "access")
        user_id = uuid.UUID(payload["sub"])
        session_id = uuid.UUID(payload["sid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from None

    session = db.get(m.UserSession, session_id)
    now = datetime.now(UTC)
    settings = get_settings()
    if (
        session is None
        or session.user_id != user_id
        or session.revoked_at is not None
        or session.expires_at < now
        or session.last_seen_at + timedelta(minutes=settings.session_idle_minutes) < now
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
    user = db.get(m.User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")

    # Sliding idle window; cheap update at most once a minute.
    if (now - session.last_seen_at).total_seconds() > 60:
        session.last_seen_at = now
        db.commit()

    principal = build_principal(db, user)
    principal.session_id = session_id
    principal.ip_address = client_ip(request)

    if settings.enforce_mfa and not user.mfa_enabled and principal.role_codes & settings.mfa_required_role_set:
        if not request.url.path.startswith("/api/auth"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Multi-factor authentication enrolment is required")
    return principal


def require(perm: str) -> Callable[[Principal], Principal]:
    def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        principal.require(perm)
        return principal

    return _dep

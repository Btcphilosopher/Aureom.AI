from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import get_settings

_ALG = "HS256"


def _now() -> datetime:
    return datetime.now(UTC)


def create_access_token(user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    s = get_settings()
    payload = {
        "sub": str(user_id),
        "sid": str(session_id),
        "typ": "access",
        "iat": _now(),
        "exp": _now() + timedelta(minutes=s.access_token_minutes),
    }
    return jwt.encode(payload, s.secret_key, algorithm=_ALG)


def create_mfa_challenge(user_id: uuid.UUID) -> str:
    s = get_settings()
    payload = {"sub": str(user_id), "typ": "mfa", "iat": _now(), "exp": _now() + timedelta(minutes=5)}
    return jwt.encode(payload, s.secret_key, algorithm=_ALG)


def decode(token: str, expected_type: str) -> dict:
    payload = jwt.decode(token, get_settings().secret_key, algorithms=[_ALG])
    if payload.get("typ") != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload

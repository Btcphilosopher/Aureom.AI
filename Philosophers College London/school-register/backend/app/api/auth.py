from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pyotp
import segno
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import client_ip, get_principal
from app.core.config import get_settings
from app.core.db import get_db
from app.schemas import LoginIn, MfaCodeIn, MfaVerifyIn, PasswordChangeIn
from app.security.access import Principal, build_principal
from app.security.passwords import hash_password, password_problems, verify_password
from app.security.tokens import create_access_token, create_mfa_challenge, decode
from app.services import audit

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _start_session(db: Session, user: m.User, request: Request, mfa_verified: bool) -> dict:
    s = get_settings()
    now = datetime.now(UTC)
    session = m.UserSession(
        user_id=user.id, expires_at=now + timedelta(hours=12), mfa_verified=mfa_verified,
        ip_address=client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:300],
        last_seen_at=now,
    )
    db.add(session)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    db.flush()
    p = build_principal(db, user)
    p.ip_address = client_ip(request)
    audit.record(db, p, "auth.login", "user", user.id, details={"mfa": mfa_verified})
    db.commit()
    return {"access_token": create_access_token(user.id, session.id), "token_type": "bearer",
            "expires_in": s.access_token_minutes * 60}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    """Password login. If MFA is enabled, returns an `mfa_challenge` to complete with /auth/mfa/verify."""
    settings = get_settings()
    user = db.scalar(select(m.User).where(func.lower(m.User.email) == body.email.lower()))
    now = datetime.now(UTC)
    generic = HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    if user is None:
        verify_password(body.password, "$2b$12$" + "x" * 53)  # equalise timing
        raise generic
    if user.locked_until and user.locked_until > now:
        raise HTTPException(status.HTTP_423_LOCKED, "Account temporarily locked after repeated failed attempts")
    if not user.is_active or not verify_password(body.password, user.password_hash):
        user.failed_logins += 1
        if user.failed_logins >= settings.max_failed_logins:
            user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
        audit.record(db, None, "auth.login_failed", "user", user.id, details={"attempts": user.failed_logins},
                     actor_type="SYSTEM")
        db.commit()
        raise generic
    if user.mfa_enabled:
        return {"mfa_required": True, "mfa_challenge": create_mfa_challenge(user.id)}
    return _start_session(db, user, request, mfa_verified=False)


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, request: Request, db: Session = Depends(get_db)):
    try:
        payload = decode(body.challenge, "mfa")
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "MFA challenge expired; sign in again") from None
    user = db.get(m.User, uuid.UUID(payload["sub"]))
    if user is None or not user.mfa_enabled or not user.mfa_secret:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "MFA not available")
    if not pyotp.TOTP(user.mfa_secret).verify(body.code, valid_window=1):
        user.failed_logins += 1
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid authentication code")
    return _start_session(db, user, request, mfa_verified=True)


@router.post("/logout")
def logout(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    session = db.get(m.UserSession, principal.session_id)
    if session:
        session.revoked_at = datetime.now(UTC)
    audit.record(db, principal, "auth.logout", "user", principal.id)
    db.commit()
    return {"ok": True}


@router.get("/me")
def me(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    u = principal.user
    insts = principal.institutions_for("register.read")
    q = select(m.Institution).order_by(m.Institution.name)
    if insts is not None:
        q = q.where(m.Institution.id.in_(insts or {uuid.uuid4()}))
    settings = get_settings()
    return {
        "id": str(u.id), "email": u.email, "full_name": u.full_name, "job_title": u.job_title,
        "mfa_enabled": u.mfa_enabled, "is_demo": u.is_demo,
        "roles": [{"role": a.role.code, "role_name": a.role.name, "scope_type": a.scope_type,
                   "institution_id": str(a.institution_id) if a.institution_id else None,
                   "institution": a.institution.name if a.institution else None,
                   "group": a.group.name if a.group else None} for a in u.role_assignments],
        "permissions": sorted(principal.permissions),
        "institutions": [{"id": str(i.id), "name": i.name, "code": i.code, "type": i.institution_type,
                          "is_demo": i.is_demo} for i in db.scalars(q)],
        "global_scope": insts is None,
        "mfa_enrolment_required": settings.enforce_mfa and not u.mfa_enabled
        and bool(principal.role_codes & settings.mfa_required_role_set),
        "demo_mode": settings.demo_mode,
    }


@router.post("/mfa/setup")
def mfa_setup(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Generate a new TOTP secret (not active until confirmed with /auth/mfa/enable)."""
    user = principal.user
    if user.mfa_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "MFA is already enabled")
    secret = pyotp.random_base32()
    user.mfa_secret = secret
    db.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="PCL School Register")
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": segno.make(uri).svg_inline(scale=4)}


@router.post("/mfa/enable")
def mfa_enable(body: MfaCodeIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    user = principal.user
    if not user.mfa_secret or not pyotp.TOTP(user.mfa_secret).verify(body.code, valid_window=1):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid code")
    user.mfa_enabled = True
    audit.record(db, principal, "auth.mfa_enabled", "user", user.id)
    db.commit()
    return {"mfa_enabled": True}


@router.post("/mfa/disable")
def mfa_disable(body: MfaCodeIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    user = principal.user
    if not user.mfa_enabled or not pyotp.TOTP(user.mfa_secret).verify(body.code, valid_window=1):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid code")
    user.mfa_enabled = False
    user.mfa_secret = None
    audit.record(db, principal, "auth.mfa_disabled", "user", user.id)
    db.commit()
    return {"mfa_enabled": False}


@router.post("/password")
def change_password(body: PasswordChangeIn, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_db)):
    user = principal.user
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    problems = password_problems(body.new_password)
    if problems:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, " ".join(problems))
    user.password_hash = hash_password(body.new_password)
    user.password_changed_at = datetime.now(UTC)
    # Revoke all other sessions.
    for s in db.scalars(select(m.UserSession).where(m.UserSession.user_id == user.id, m.UserSession.revoked_at.is_(None),
                                                     m.UserSession.id != principal.session_id)):
        s.revoked_at = datetime.now(UTC)
    audit.record(db, principal, "auth.password_changed", "user", user.id)
    db.commit()
    return {"ok": True}


@router.get("/sessions")
def sessions(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.UserSession).where(m.UserSession.user_id == principal.id)
                      .order_by(m.UserSession.created_at.desc()).limit(20))
    return [{"id": str(s.id), "created_at": s.created_at.isoformat(), "last_seen_at": s.last_seen_at.isoformat(),
             "ip_address": s.ip_address, "user_agent": s.user_agent, "revoked": s.revoked_at is not None,
             "current": s.id == principal.session_id, "mfa_verified": s.mfa_verified} for s in rows]

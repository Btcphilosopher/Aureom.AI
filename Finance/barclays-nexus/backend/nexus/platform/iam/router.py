from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.platform.iam import service as iam
from nexus.platform.iam.deps import AuthContext, auth_context, auth_context_mfa_pending, require
from nexus.platform.iam.schemas import (
    DirectoryEntry, LoginRequest, LoginResponse, Me, MfaCode, MfaEnrolment, PasswordChange,
)
from nexus.platform.refdata.models import Desk

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])
directory_router = APIRouter(prefix="/api/v1/directory", tags=["Directory"])


def _set_cookies(response: Response, token: str, csrf: str) -> None:
    s = get_settings()
    max_age = s.session_absolute_hours * 3600
    common = dict(max_age=max_age, secure=s.cookie_secure, samesite="strict", path="/")
    response.set_cookie(s.session_cookie_name, token, httponly=True, **common)
    response.set_cookie(s.csrf_cookie_name, csrf, httponly=False, **common)


@router.post("/login", response_model=LoginResponse, summary="Sign in with username and password")
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> LoginResponse:
    result = iam.authenticate(
        db, body.username, body.password,
        ip=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
    )
    csrf = iam.csrf_token_for(result.session)
    _set_cookies(response, result.token, csrf)
    return LoginResponse(token=result.token, csrf_token=csrf, mfa_required=result.mfa_required,
                         expires_at=result.session.expires_at)


@router.post("/logout", status_code=204, summary="End the current session")
def logout(auth: AuthContext = Depends(auth_context_mfa_pending), db: Session = Depends(get_db)) -> Response:
    iam.logout(db, auth.session, auth.actor)
    s = get_settings()
    response = Response(status_code=204)
    response.delete_cookie(s.session_cookie_name, path="/")
    response.delete_cookie(s.csrf_cookie_name, path="/")
    return response


@router.get("/me", response_model=Me, summary="The signed-in user, roles and effective permissions")
def me(auth: AuthContext = Depends(auth_context), db: Session = Depends(get_db)) -> Me:
    u = auth.user
    desk = db.get(Desk, u.desk_id) if u.desk_id else None
    return Me(
        id=u.id, username=u.username, email=u.email, full_name=u.full_name, job_title=u.job_title, desk_id=u.desk_id,
        desk_code=desk.code if desk else None, region=u.region, roles=sorted(auth.actor.roles),
        permissions=sorted(auth.actor.permissions), mfa_enabled=u.mfa_enabled,
        session_expires_at=auth.session.expires_at, csrf_token=iam.csrf_token_for(auth.session),
    )


@router.post("/mfa/verify", status_code=204, summary="Complete sign-in with a TOTP code")
def mfa_verify(body: MfaCode, auth: AuthContext = Depends(auth_context_mfa_pending), db: Session = Depends(get_db)) -> Response:
    iam.verify_mfa(db, auth.user, auth.session, body.code)
    return Response(status_code=204)


@router.post("/mfa/enrol", response_model=MfaEnrolment, summary="Start TOTP enrolment")
def mfa_enrol(auth: AuthContext = Depends(auth_context_mfa_pending), db: Session = Depends(get_db)) -> MfaEnrolment:
    secret, uri = iam.begin_mfa_enrolment(db, auth.actor)
    return MfaEnrolment(secret=secret, otpauth_uri=uri)


@router.post("/mfa/confirm", status_code=204, summary="Confirm TOTP enrolment with a first code")
def mfa_confirm(body: MfaCode, auth: AuthContext = Depends(auth_context_mfa_pending), db: Session = Depends(get_db)) -> Response:
    iam.confirm_mfa_enrolment(db, auth.actor, auth.session, body.code)
    return Response(status_code=204)


@router.post("/password", status_code=204, summary="Change own password (revokes other sessions)")
def change_password(body: PasswordChange, auth: AuthContext = Depends(auth_context), db: Session = Depends(get_db)) -> Response:
    actor: Actor = auth.actor
    iam.change_password(db, actor, body.current_password, body.new_password)
    return Response(status_code=204)


@directory_router.get("/users", response_model=list[DirectoryEntry],
                      summary="Active staff for pickers (names, desk and roles only)")
def directory(
    role: str | None = Query(default=None, max_length=40), q: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
    _: Actor = Depends(require("client.create", "client.update", "transaction.create", "admin.users.read", any_of=True)),
) -> list[DirectoryEntry]:
    users = iam.directory(db, role=role, q=q)
    desks = {desk_id: code for desk_id, code in db.execute(select(Desk.id, Desk.code))}
    return [DirectoryEntry(id=u.id, username=u.username, full_name=u.full_name, job_title=u.job_title,
                           desk_code=desks.get(u.desk_id), roles=sorted(u.role_codes)) for u in users]

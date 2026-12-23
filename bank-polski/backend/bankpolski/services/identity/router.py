from datetime import date

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field

from ...shared import approvals, crypto
from ...shared.auth import Ctx, permit
from ...shared.config import settings
from ...shared.errors import DomainError
from ...shared.web import Where, page
from . import service

router = APIRouter(prefix="/identity", tags=["Identity and Access"])


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, pattern=r"^\d{6}$")


class Code(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


class NewUser(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9._-]{3,40}$")
    display_name: str = Field(min_length=2, max_length=100)
    locale: str = Field(default="pl", pattern="^(en|pl)$")


class Roles(BaseModel):
    roles: list[str]


class Password(BaseModel):
    current: str
    new: str


class Vote(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    comment: str | None = Field(default=None, max_length=500)


@router.get("/environment")
def environment():
    return {"environment": settings().env, "payment_rails": settings().payment_rails, "market_data": settings().market_data}


@router.post("/login")
def login(body: Login, request: Request, user_agent: str = Header(default="")):
    return service.login(body.username, body.password, body.code, request.client.host if request.client else None, user_agent)


@router.post("/mfa/enrol")
def enrol(body: Code, authorization: str = Header()):
    return service.enrol_mfa(authorization.removeprefix("Bearer "), body.code)


@router.get("/development/code/{username}")
def development_code(username: str):
    return service.development_code(username)


@router.get("/me")
def me(ctx: Ctx = Depends(permit())):
    u = ctx.user
    with ctx.tx() as db:
        pending = 0
        if u.kind == "STAFF" or u.can("portal.approve"):
            w, p = approvals.visible_filter(u)
            pending = db.val(f"SELECT count(*) FROM iam.approval_requests r WHERE r.status='PENDING' AND r.requested_by<>%s AND {w}", [u.user_id, *p])
        return {"id": u.user_id, "username": u.username, "display_name": u.display_name, "kind": u.kind, "customer_id": u.customer_id, "roles": u.roles,
                "permissions": sorted(u.permissions), "approval_limit": u.approval_limit, "locale": u.locale, "pending_approvals": pending,
                "business_date": db.today, "environment": settings().env}


@router.post("/step-up")
def step_up(body: Code, ctx: Ctx = Depends(permit())):
    with ctx.tx() as db:
        return service.step_up(db, body.code)


@router.post("/logout")
def logout(ctx: Ctx = Depends(permit())):
    with ctx.tx() as db:
        db.exec("UPDATE iam.sessions SET revoked_at=now(), revoked_by=%s WHERE id=%s", (ctx.user.user_id, ctx.user.session_id))
        db.audit("logout", "user", ctx.user.user_id)
    return {"ok": True}


@router.put("/me/locale/{locale}")
def set_locale(locale: str, ctx: Ctx = Depends(permit())):
    if locale not in ("en", "pl"):
        raise DomainError("VALIDATION", field="locale")
    with ctx.tx() as db:
        db.exec("UPDATE iam.users SET locale=%s WHERE id=%s", (locale, ctx.user.user_id))
        db.audit("user.locale_changed", "user", ctx.user.user_id, locale=locale)
    return {"locale": locale}


@router.put("/me/password")
def change_password(body: Password, ctx: Ctx = Depends(permit(step_up=True))):
    with ctx.tx() as db:
        if not crypto.verify_password(db.val("SELECT password_hash FROM iam.users WHERE id=%s", (ctx.user.user_id,)), body.current):
            raise DomainError("BAD_CREDENTIALS")
        db.exec("UPDATE iam.users SET password_hash=%s WHERE id=%s", (crypto.hash_password(body.new), ctx.user.user_id))
        db.exec("UPDATE iam.sessions SET revoked_at=now() WHERE user_id=%s AND id<>%s AND revoked_at IS NULL", (ctx.user.user_id, ctx.user.session_id))
        db.audit("user.password_changed", "user", ctx.user.user_id)
    return {"ok": True}


# ── administration ──
@router.get("/users")
def users(q: str = "", kind: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("iam.view"))):
    w = Where().add("u.kind=%s", kind).add("(u.username ILIKE %s OR u.display_name ILIKE %s)", f"%{q}%" if q else "")
    with ctx.tx() as db:
        return page(db, """u.id, u.username, u.display_name, u.kind, u.status, u.mfa_enabled, u.last_login_at, u.locked_until,
            ARRAY(SELECT role_code FROM iam.user_roles r WHERE r.user_id=u.id ORDER BY 1) AS roles""", "iam.users u", w, "u.kind DESC, u.username", limit, offset)


@router.post("/users", status_code=201)
def create_user(body: NewUser, ctx: Ctx = Depends(permit("iam.manage", step_up=True))):
    with ctx.tx() as db:
        return service.create_user(db, body.username, body.display_name, "STAFF", None, locale=body.locale)


@router.put("/users/{user_id}/roles", status_code=202)
def set_roles(user_id: int, body: Roles, ctx: Ctx = Depends(permit("iam.manage", step_up=True))):
    with ctx.tx() as db:
        return service.set_roles_request(db, user_id, body.roles)


@router.post("/users/{user_id}/status/{status}")
def set_status(user_id: int, status: str, ctx: Ctx = Depends(permit("iam.manage"))):
    if status not in ("ACTIVE", "DISABLED") or user_id == ctx.user.user_id:
        raise DomainError("VALIDATION")
    with ctx.tx() as db:
        db.need("UPDATE iam.users SET status=%s, failed_logins=0, locked_until=NULL WHERE id=%s RETURNING id", (status, user_id))
        if status == "DISABLED":
            db.exec("UPDATE iam.sessions SET revoked_at=now(), revoked_by=%s WHERE user_id=%s AND revoked_at IS NULL", (ctx.user.user_id, user_id))
        db.audit("user.status_changed", "user", user_id, status=status)
    return {"status": status}


@router.get("/roles")
def roles(ctx: Ctx = Depends(permit("iam.view"))):
    with ctx.tx() as db:
        return {"roles": db.all("""SELECT r.*, ARRAY(SELECT permission_code FROM iam.role_permissions p WHERE p.role_code=r.code ORDER BY 1) AS permissions,
                    (SELECT count(*) FROM iam.user_roles u WHERE u.role_code=r.code) AS members FROM iam.roles r ORDER BY r.audience DESC, r.code"""),
                "permissions": db.all("SELECT * FROM iam.permissions ORDER BY code")}


@router.get("/sessions")
def sessions(active: bool = True, ctx: Ctx = Depends(permit("iam.view"))):
    with ctx.tx() as db:
        return db.all(f"""SELECT s.id, u.username, u.kind, s.created_at, s.last_seen_at, s.expires_at, s.ip, s.user_agent, s.revoked_at
            FROM iam.sessions s JOIN iam.users u ON u.id=s.user_id {"WHERE s.revoked_at IS NULL AND s.expires_at > now()" if active else ""}
            ORDER BY s.last_seen_at DESC LIMIT 200""")


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, ctx: Ctx = Depends(permit("iam.manage", "iam.approve"))):
    with ctx.tx() as db:
        db.need("UPDATE iam.sessions SET revoked_at=now(), revoked_by=%s WHERE id=%s AND revoked_at IS NULL RETURNING id", (ctx.user.user_id, session_id))
        db.audit("session.revoked", "session", session_id)
    return {"ok": True}


# ── approvals ──
@router.get("/approvals")
def list_approvals(status: str = "PENDING", mine: bool = False, limit: int = 100, ctx: Ctx = Depends(permit())):
    with ctx.tx() as db:
        clause, params = approvals.visible_filter(ctx.user)
        if mine:
            clause, params = "r.requested_by=%s", [ctx.user.user_id]
        return db.all(f"""SELECT r.id, r.operation, r.entity_type, r.entity_id, r.title, r.payload, r.amount_pln, r.permission, r.required, r.status,
                r.requested_at, r.decided_at, u.display_name AS requested_by_name, r.requested_by = %s AS own,
                (SELECT count(*) FROM iam.approval_votes v WHERE v.request_id=r.id AND decision='APPROVE') AS approvals,
                (SELECT COALESCE(json_agg(json_build_object('user', vu.display_name, 'decision', v.decision, 'comment', v.comment, 'at', v.voted_at) ORDER BY v.voted_at), '[]')
                 FROM iam.approval_votes v JOIN iam.users vu ON vu.id=v.user_id WHERE v.request_id=r.id) AS votes
            FROM iam.approval_requests r JOIN iam.users u ON u.id=r.requested_by
            WHERE (%s = '' OR r.status = %s) AND {clause} ORDER BY r.id DESC LIMIT %s""", [ctx.user.user_id, status, status, *params, min(limit, 500)])


@router.post("/approvals/{request_id}/vote")
def vote(request_id: int, body: Vote, ctx: Ctx = Depends(permit(step_up=True))):
    with ctx.tx() as db:
        return approvals.vote(db, request_id, body.decision, body.comment)


# ── audit ──
@router.get("/audit")
def audit(q: str = "", action: str = "", entity_type: str = "", entity_id: str = "", username: str = "", date_from: date | None = None, date_to: date | None = None,
          limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("audit.view"))):
    w = (Where().add("action LIKE %s", f"{action}%" if action else "").add("entity_type=%s", entity_type).add("entity_id=%s", entity_id)
         .add("username=%s", username).add("at >= %s", date_from).add("at < %s::date + 1", date_to)
         .add("(details::text ILIKE %s OR action ILIKE %s)", f"%{q}%" if q else ""))
    with ctx.tx() as db:
        return page(db, "id, audit_ref, at, username, service, action, entity_type, entity_id, details, ip, request_id, record_hash", "audit.records", w, "id DESC", limit, offset)

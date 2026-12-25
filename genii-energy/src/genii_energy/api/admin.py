"""People, organisation, audit and the state of the installation."""

from __future__ import annotations

import csv
import io
import secrets
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select

from genii_energy import __version__
from genii_energy.api import shapes
from genii_energy.api.deps import Config, Reader, Store, Work, may, refuse
from genii_energy.db import tables as t
from genii_energy.db.base import now
from genii_energy.db.repository import Repository
from genii_energy.model.components import KINDS
from genii_energy.security import crypto
from genii_energy.security.roles import MATURITY, MEANING, PERMISSIONS, ROLES, Role
from genii_energy.templates import TEMPLATES

router = APIRouter(tags=["Administration"])
People = Annotated[Repository, Depends(may("manage_users"))]
Owner = Annotated[Repository, Depends(may("manage_organisation"))]
Auditor = Annotated[Repository, Depends(may("read_audit"))]


class NewMember(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    role: Role


class MemberChange(BaseModel):
    role: Role | None = None
    reset_password: bool = False
    reset_mfa: bool = False


class OrganisationChange(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    require_mfa: bool | None = None
    require_second_person: bool | None = None


class NewOrganisation(BaseModel):
    name: str = Field(min_length=1, max_length=120)


def person(u: t.User, m: t.Membership) -> dict[str, Any]:
    return {"id": u.id, "name": u.name, "email": u.email, "role": m.role, "mfa": u.totp_confirmed, "active": u.active, "must_change_password": u.must_change_password, "since": m.created_at}


def member(repo: Repository, user_id: str) -> tuple[t.User, t.Membership]:
    row = repo.s.execute(select(t.User, t.Membership).join(t.Membership, t.Membership.user_id == t.User.id).where(t.User.id == user_id, t.Membership.organisation_id == repo.org)).first()
    if row is None:
        raise refuse(404, "member", "There is no such member")
    return row[0], row[1]


@router.get("/members")
def members(repo: People) -> list[dict[str, Any]]:
    """People of the organisation, their roles and whether they use a second factor."""
    rows = repo.s.execute(select(t.User, t.Membership).join(t.Membership, t.Membership.user_id == t.User.id).where(t.Membership.organisation_id == repo.org).order_by(t.User.name))
    return [person(u, m) for u, m in rows]


@router.post("/members", status_code=201)
def add_member(given: NewMember, repo: People) -> dict[str, Any]:
    """Add a person. Someone new gets a password that works once, which is shown only in this answer."""
    email, temporary = given.email.lower(), None
    user = repo.s.scalar(select(t.User).where(t.User.email == email))
    if user is None:
        temporary = secrets.token_urlsafe(15)
        user = t.User(email=email, name=given.name, password_hash=crypto.hash_password(temporary), must_change_password=True)
        repo.s.add(user)
        repo.s.flush()
    elif repo.s.scalar(select(t.Membership).where(t.Membership.user_id == user.id, t.Membership.organisation_id == repo.org)):
        raise refuse(409, "member", "This person is already a member")
    m = repo.add(t.Membership(user_id=user.id, role=given.role))
    repo.audit("member.add", "user", user.id, role=given.role)
    return {**person(user, m), "temporary_password": temporary}


@router.patch("/members/{user_id}")
def change_member(user_id: str, given: MemberChange, repo: People) -> dict[str, Any]:
    """Change a role, or reset the password or second factor. The last administrator stays an administrator."""
    user, m = member(repo, user_id)
    if given.role and given.role != m.role:
        _keep_an_admin(repo, m)
        m.role = given.role
    temporary = None
    if given.reset_password or given.reset_mfa:
        if repo.s.scalar(select(func.count()).select_from(t.Membership).where(t.Membership.user_id == user.id)) != 1:
            raise refuse(403, "shared", "This account belongs to other organisations too, so only its owner can change its sign-in")
        if given.reset_password:
            temporary = secrets.token_urlsafe(15)
            user.password_hash, user.must_change_password = crypto.hash_password(temporary), True
        if given.reset_mfa:
            user.totp_secret, user.totp_confirmed, user.totp_last_step = None, False, None
        repo.s.execute(delete(t.SignIn).where(t.SignIn.user_id == user.id))
    repo.audit("member.change", "user", user.id, role=given.role, reset_password=given.reset_password, reset_mfa=given.reset_mfa)
    return {**person(user, m), "temporary_password": temporary}


@router.delete("/members/{user_id}")
def remove_member(user_id: str, repo: People) -> dict[str, Any]:
    """Take a person out of the organisation. What they wrote keeps their name."""
    user, m = member(repo, user_id)
    _keep_an_admin(repo, m)
    repo.s.delete(m)
    repo.s.execute(delete(t.SignIn).where(t.SignIn.user_id == user.id, t.SignIn.organisation_id == repo.org))
    repo.audit("member.remove", "user", user.id)
    return {"ok": True}


def _keep_an_admin(repo: Repository, m: t.Membership) -> None:
    if m.role == "admin" and repo.count(t.Membership, t.Membership.role == "admin") == 1:
        raise refuse(409, "last_admin", "The organisation needs at least one administrator")


@router.patch("/organisation")
def change_organisation(given: OrganisationChange, repo: Owner) -> dict[str, Any]:
    """Rename the organisation, or require a second factor for everybody or a second person for approvals."""
    o = repo.s.get_one(t.Organisation, repo.org)
    for k, v in given.model_dump(exclude_none=True).items():
        setattr(o, k, v)
    repo.audit("organisation.change", "organisation", o.id, **given.model_dump(exclude_none=True))
    return {"id": o.id, "name": o.name, "require_mfa": o.require_mfa, "require_second_person": o.require_second_person}


@router.post("/organisations", status_code=201)
def new_organisation(given: NewOrganisation, repo: Owner) -> dict[str, Any]:
    """Another organisation, separate from this one, with the same person as its administrator."""
    o = t.Organisation(name=given.name)
    repo.s.add(o)
    repo.s.flush()
    repo.s.add(t.Membership(organisation_id=o.id, user_id=repo.user_id, role="admin"))
    Repository(repo.s, o.id, repo.user_id, repo.actor).audit("organisation.create", "organisation", o.id, name=o.name)
    return {"id": o.id, "name": o.name}


@router.get("/audit")
def audit(repo: Auditor, action: str | None = None, before: int | None = None, limit: int = Query(100, ge=1, le=1000)) -> list[dict[str, Any]]:
    """The record of what happened, newest first."""
    where = [t.AuditRecord.number < before] if before else []
    if action:
        where.append(t.AuditRecord.action.startswith(action))
    return [shapes.row(x, "id") for x in repo.find(t.AuditRecord, *where, order=t.AuditRecord.number.desc(), limit=limit)]


@router.get("/audit/verify")
def verify(repo: Auditor) -> dict[str, Any]:
    """Recompute the chain of hashes."""
    n, broken = repo.verify_audit()
    return {"records": n, "intact": broken is None, "first_broken": broken}


@router.get("/audit/export")
def export(repo: Auditor) -> Response:
    """The audit record as CSV."""
    from genii_energy.api.runs import _safe

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["number", "at", "actor", "action", "object_type", "object_id", "detail", "previous_hash", "hash"])
    for x in repo.find(t.AuditRecord, order=t.AuditRecord.number, limit=100_000):
        w.writerow([x.number, x.at.isoformat(), _safe(x.actor), x.action, x.object_type, x.object_id, _safe(str(x.detail)), x.previous_hash, x.hash])
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="audit.csv"'})


@router.get("/catalogue")
def catalogue(repo: Reader) -> dict[str, Any]:
    """What a model can hold, with units and limits, and the reference systems."""
    return {
        "components": {k: c.model_json_schema() for k, c in KINDS.items()}, "templates": [{"key": k, "title": v[0], "description": v[1]} for k, v in TEMPLATES.items()],
        "roles": list(ROLES), "permissions": PERMISSIONS, "maturity": [{"key": k, "meaning": MEANING[k]} for k in MATURITY],
    }  # fmt: skip


@router.get("/system")
def system(repo: Reader, db: Store, config: Config, work: Work) -> dict[str, Any]:
    """How this installation is doing."""
    jobs = dict(repo.s.execute(select(t.Job.state, func.count()).where(t.Job.organisation_id == repo.org, t.Job.created_at > now() - timedelta(days=1)).group_by(t.Job.state)).all())
    waiting = repo.s.scalar(select(func.min(t.Job.created_at)).where(t.Job.organisation_id == repo.org, t.Job.state == "queued"))
    return {
        "version": __version__, "environment": config.env, "database": "PostgreSQL" if db.postgres else "SQLite", "redis": bool(config.redis_url), "jobs_today": jobs,
        "oldest_waiting_seconds": round((now() - waiting).total_seconds()) if waiting else None, "language_model": config.anthropic_model if work.interpreter() else None,
        "read_only": True, "note": "GENII Energy has no connection to any control system and cannot operate equipment or trade.",
    }  # fmt: skip

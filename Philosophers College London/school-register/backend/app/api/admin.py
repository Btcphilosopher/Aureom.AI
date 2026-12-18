"""Institutions, Child ID schemes, users & roles, identity reconciliation, audit and governance."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.api.students import load_student
from app.core.db import get_db
from app.schemas import (
    CampusIn,
    DsrIn,
    DsrUpdateIn,
    GroupIn,
    IdSchemeIn,
    InstitutionIn,
    InstitutionUpdateIn,
    MergeIn,
    ReconcileDecisionIn,
    RoleAssignmentIn,
    UserIn,
    UserUpdateIn,
)
from app.security.access import Principal
from app.security.passwords import hash_password, password_problems
from app.services import academic_years as ay
from app.services import audit, governance, identity
from app.services.child_id import format_child_id
from app.services.common import conflict, get_or_404

router = APIRouter(tags=["Administration", "Security & audit"])


# ---- institutions --------------------------------------------------------------------------
def _inst_out(db: Session, i: m.Institution) -> dict:
    pupils = db.scalar(select(func.count()).select_from(m.Enrolment).where(
        m.Enrolment.institution_id == i.id, m.Enrolment.status == "ACTIVE"))
    return {"id": str(i.id), "name": i.name, "code": i.code, "institution_type": i.institution_type,
            "group_id": str(i.group_id) if i.group_id else None, "group": i.group.name if i.group else None,
            "id_scheme_id": str(i.id_scheme_id) if i.id_scheme_id else None, "address": i.address, "phone": i.phone,
            "email": i.email, "headteacher": i.headteacher, "participating": i.participating, "is_active": i.is_active,
            "is_demo": i.is_demo, "active_pupils": pupils,
            "campuses": [{"id": str(c.id), "name": c.name, "address": c.address}
                         for c in db.scalars(select(m.Campus).where(m.Campus.institution_id == i.id))]}


@router.get("/institutions")
def list_institutions(all_network: bool = False, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_db)):
    """Institutions in the user's scope. `all_network=true` lists every participating school (names only),
    e.g. to pick a transfer destination."""
    q = select(m.Institution).order_by(m.Institution.name)
    if all_network:
        return [{"id": str(i.id), "name": i.name, "code": i.code, "institution_type": i.institution_type,
                 "participating": i.participating}
                for i in db.scalars(q.where(m.Institution.is_active.is_(True)))]
    scope = principal.institutions_for("register.read")
    if scope is not None:
        q = q.where(m.Institution.id.in_(scope or {uuid.uuid4()}))
    return [_inst_out(db, i) for i in db.scalars(q)]


@router.post("/institutions", status_code=201)
def create_institution(body: InstitutionIn, principal: Principal = Depends(require("admin.institutions")),
                       db: Session = Depends(get_db)):
    if db.scalar(select(m.Institution.id).where(m.Institution.code == body.code)):
        raise conflict("Institution code already in use")
    i = m.Institution(**body.model_dump(exclude={"year_group_codes"}))
    db.add(i)
    db.flush()
    if body.year_group_codes:
        ay.create_year_groups(db, i, body.year_group_codes)
    audit.record(db, principal, "institution.create", "institution", i.id, institution_id=i.id, details={"code": i.code})
    db.commit()
    return _inst_out(db, i)


@router.patch("/institutions/{institution_id}")
def update_institution(institution_id: str, body: InstitutionUpdateIn,
                       principal: Principal = Depends(require("admin.institutions")), db: Session = Depends(get_db)):
    i = get_or_404(db, m.Institution, institution_id, "Institution")
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(i, k, v)
    audit.record(db, principal, "institution.update", "institution", i.id, institution_id=i.id,
                 details={k: str(v) for k, v in data.items()})
    db.commit()
    return _inst_out(db, i)


@router.post("/institutions/{institution_id}/campuses", status_code=201)
def add_campus(institution_id: str, body: CampusIn, principal: Principal = Depends(require("admin.institutions")),
               db: Session = Depends(get_db)):
    i = get_or_404(db, m.Institution, institution_id, "Institution")
    c = m.Campus(institution_id=i.id, **body.model_dump())
    db.add(c)
    audit.record(db, principal, "institution.campus_add", "campus", None, institution_id=i.id, details=body.model_dump())
    db.commit()
    return _inst_out(db, i)


@router.get("/institution-groups")
def list_groups(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups = db.scalars(select(m.InstitutionGroup).order_by(m.InstitutionGroup.level, m.InstitutionGroup.name))
    return [{"id": str(g.id), "name": g.name, "code": g.code, "level": g.level,
             "parent_id": str(g.parent_id) if g.parent_id else None} for g in groups]


@router.post("/institution-groups", status_code=201)
def create_group(body: GroupIn, principal: Principal = Depends(require("admin.institutions")), db: Session = Depends(get_db)):
    if db.scalar(select(m.InstitutionGroup.id).where(m.InstitutionGroup.code == body.code)):
        raise conflict("Group code already in use")
    g = m.InstitutionGroup(**body.model_dump())
    db.add(g)
    db.flush()
    audit.record(db, principal, "institution_group.create", "institution_group", g.id)
    db.commit()
    return {"id": str(g.id)}


@router.get("/id-schemes")
def list_schemes(principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    return [{"id": str(s.id), "name": s.name, "prefix": s.prefix, "digits": s.digits, "separator": s.separator,
             "check_digit": s.check_digit, "allocation": s.allocation, "issued_count": s.issued_count,
             "is_default": s.is_default, "example": format_child_id(s, 1)}
            for s in db.scalars(select(m.IdScheme).order_by(m.IdScheme.created_at))]


@router.post("/id-schemes", status_code=201)
def create_scheme(body: IdSchemeIn, principal: Principal = Depends(require("admin.institutions")),
                  db: Session = Depends(get_db)):
    if db.scalar(select(m.IdScheme.id).where(m.IdScheme.prefix == body.prefix)):
        raise conflict("Prefix already used by another scheme")
    s = m.IdScheme(**body.model_dump(), next_value=1, issued_count=0, is_default=False)
    db.add(s)
    db.flush()
    audit.record(db, principal, "id_scheme.create", "id_scheme", s.id, details=body.model_dump())
    db.commit()
    return {"id": str(s.id), "example": format_child_id(s, 1)}


# ---- users & roles -------------------------------------------------------------------------
def _user_out(u: m.User) -> dict:
    return {"id": str(u.id), "email": u.email, "full_name": u.full_name, "job_title": u.job_title,
            "is_active": u.is_active, "mfa_enabled": u.mfa_enabled, "is_demo": u.is_demo,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "locked": bool(u.locked_until and u.locked_until > datetime.now(UTC)),
            "roles": [{"id": str(a.id), "role": a.role.code, "role_name": a.role.name, "scope_type": a.scope_type,
                       "institution_id": str(a.institution_id) if a.institution_id else None,
                       "institution": a.institution.name if a.institution else None,
                       "group": a.group.name if a.group else None} for a in u.role_assignments]}


def _can_manage_assignment(principal: Principal, scope_type: str, institution_id, group_id) -> bool:
    if principal.institutions_for("admin.users") is None:
        return True
    if scope_type == "INSTITUTION":
        return principal.can_at("admin.users", institution_id)
    return False


@router.get("/users")
def list_users(principal: Principal = Depends(require("admin.users")), db: Session = Depends(get_db)):
    scope = principal.institutions_for("admin.users")
    q = select(m.User).order_by(m.User.full_name)
    if scope is not None:
        q = q.where(m.User.id.in_(select(m.UserRoleAssignment.user_id).where(
            m.UserRoleAssignment.institution_id.in_(scope or {uuid.uuid4()}))))
    return [_user_out(u) for u in db.scalars(q)]


@router.post("/users", status_code=201)
def create_user(body: UserIn, principal: Principal = Depends(require("admin.users")), db: Session = Depends(get_db)):
    problems = password_problems(body.password)
    if problems:
        raise HTTPException(400, " ".join(problems))
    if db.scalar(select(m.User.id).where(func.lower(m.User.email) == body.email.lower())):
        raise conflict("A user with that email already exists")
    u = m.User(email=body.email.lower(), full_name=body.full_name, job_title=body.job_title,
               password_hash=hash_password(body.password), password_changed_at=datetime.now(UTC))
    db.add(u)
    db.flush()
    audit.record(db, principal, "user.create", "user", u.id, details={"email": u.email})
    db.commit()
    return _user_out(u)


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserUpdateIn, principal: Principal = Depends(require("admin.users")),
                db: Session = Depends(get_db)):
    u = get_or_404(db, m.User, user_id, "User")
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(u, k, v)
    if data.get("is_active") is False:
        for s in db.scalars(select(m.UserSession).where(m.UserSession.user_id == u.id, m.UserSession.revoked_at.is_(None))):
            s.revoked_at = datetime.now(UTC)
    audit.record(db, principal, "user.update", "user", u.id, details={k: str(v) for k, v in data.items()})
    db.commit()
    return _user_out(u)


@router.post("/users/{user_id}/unlock")
def unlock_user(user_id: str, principal: Principal = Depends(require("admin.users")), db: Session = Depends(get_db)):
    u = get_or_404(db, m.User, user_id, "User")
    u.locked_until = None
    u.failed_logins = 0
    audit.record(db, principal, "user.unlock", "user", u.id)
    db.commit()
    return _user_out(u)


@router.post("/users/{user_id}/roles", status_code=201)
def assign_role(user_id: str, body: RoleAssignmentIn, principal: Principal = Depends(require("admin.users")),
                db: Session = Depends(get_db)):
    u = get_or_404(db, m.User, user_id, "User")
    role = db.scalar(select(m.Role).where(m.Role.code == body.role_code))
    if role is None:
        raise HTTPException(400, "Unknown role")
    if not _can_manage_assignment(principal, body.scope_type, body.institution_id, body.group_id):
        raise HTTPException(403, "You cannot grant roles at that scope")
    if role.code in {"SYSTEM_ADMIN", "NETWORK_ADMIN"} and principal.institutions_for("admin.users") is not None:
        raise HTTPException(403, "Only global administrators can grant network-level roles")
    a = m.UserRoleAssignment(user_id=u.id, role_id=role.id, scope_type=body.scope_type, group_id=body.group_id,
                             institution_id=body.institution_id, granted_by_id=principal.id)
    db.add(a)
    db.flush()
    audit.record(db, principal, "user.role_grant", "user", u.id, institution_id=body.institution_id,
                 details={"role": role.code, "scope": body.scope_type})
    db.commit()
    db.refresh(u)
    return _user_out(u)


@router.delete("/role-assignments/{assignment_id}")
def revoke_role(assignment_id: str, principal: Principal = Depends(require("admin.users")), db: Session = Depends(get_db)):
    a = get_or_404(db, m.UserRoleAssignment, assignment_id)
    if not _can_manage_assignment(principal, a.scope_type, a.institution_id, a.group_id):
        raise HTTPException(403, "You cannot revoke roles at that scope")
    if a.user_id == principal.id and a.role.code == "SYSTEM_ADMIN":
        raise HTTPException(400, "You cannot remove your own system administrator role")
    audit.record(db, principal, "user.role_revoke", "user", a.user_id, institution_id=a.institution_id,
                 details={"role": a.role.code})
    db.delete(a)
    db.commit()
    return {"ok": True}


@router.get("/roles")
def roles(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [{"code": r.code, "name": r.name, "description": r.description,
             "permissions": sorted(p.code for p in r.permissions)} for r in db.scalars(select(m.Role).order_by(m.Role.name))]


@router.get("/permissions")
def permissions(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [{"code": p.code, "description": p.description, "is_sensitive": p.is_sensitive}
            for p in db.scalars(select(m.Permission).order_by(m.Permission.code))]


# ---- identity reconciliation ---------------------------------------------------------------
@router.get("/identity/reconciliations")
def list_reconciliations(status: str = "OPEN", principal: Principal = Depends(require("identity.reconcile")),
                         db: Session = Depends(get_db)):
    cases = db.scalars(select(m.IdentityReconciliation).where(m.IdentityReconciliation.status == status)
                       .order_by(m.IdentityReconciliation.score.desc())).all()
    ids = {c.primary_student_id for c in cases} | {c.candidate_student_id for c in cases if c.candidate_student_id}
    studs = {s.id: s for s in db.scalars(select(m.Student).where(m.Student.id.in_(ids)))}
    scope = principal.institutions_for("identity.reconcile")
    from app.services.register import current_placements

    places = current_placements(db, list(ids))

    def card(sid):
        s = studs.get(sid)
        if not s:
            return None
        p = places.get(sid, {})
        return {"student_id": str(s.id), "child_id": s.child_id, "legal_name": f"{s.legal_first_name} {s.middle_names or ''} {s.legal_surname}".replace("  ", " "),
                "preferred_name": s.preferred_name, "date_of_birth": s.date_of_birth.isoformat(), "postcode": s.postcode,
                "status": s.status, "school": p.get("school"), "year_group": p.get("year_group"),
                "registered": s.original_registration_date.isoformat()}

    out = []
    for c in cases:
        if scope is not None:
            insts = set(db.scalars(select(m.Enrolment.institution_id).where(
                m.Enrolment.student_id.in_([c.primary_student_id, c.candidate_student_id]))))
            if not insts & scope:
                continue
        out.append({"id": str(c.id), "score": c.score, "reasons": c.reasons, "source": c.source, "status": c.status,
                    "decision": c.decision, "decision_note": c.decision_note, "primary": card(c.primary_student_id),
                    "candidate": card(c.candidate_student_id), "created_at": c.created_at.isoformat()})
    return out


@router.post("/identity/scan")
def scan(principal: Principal = Depends(require("identity.reconcile")), db: Session = Depends(get_db)):
    opened = identity.scan_for_duplicates(db, principal, principal.institutions_for("identity.reconcile"))
    db.commit()
    return {"opened": opened}


@router.post("/identity/reconciliations/{case_id}/decide")
def decide(case_id: str, body: ReconcileDecisionIn, principal: Principal = Depends(require("identity.reconcile")),
           db: Session = Depends(get_db)):
    case = get_or_404(db, m.IdentityReconciliation, case_id)
    load_student(db, principal, case.primary_student_id, "identity.reconcile")
    identity.resolve_reconciliation(db, principal, case, body.decision, body.note)
    db.commit()
    return {"ok": True}


@router.post("/identity/merge")
def merge(body: MergeIn, principal: Principal = Depends(require("identity.reconcile")), db: Session = Depends(get_db)):
    primary = load_student(db, principal, body.primary_student_id, "identity.reconcile")
    dup = load_student(db, principal, body.duplicate_student_id, "identity.reconcile")
    identity.merge_students(db, principal, primary, dup, body.reason)
    db.commit()
    return {"retained_child_id": primary.child_id, "retired_child_id": dup.child_id}


# ---- audit & governance --------------------------------------------------------------------
@router.get("/audit")
def audit_log(action: str | None = None, user_email: str | None = None, student_id: uuid.UUID | None = None,
              actor_type: str | None = None, limit: int = Query(200, le=1000), before_id: int | None = None,
              principal: Principal = Depends(require("audit.read")), db: Session = Depends(get_db)):
    q = select(m.AuditLog)
    scope = principal.institutions_for("audit.read")
    if scope is not None:
        q = q.where(m.AuditLog.institution_id.in_(scope or {uuid.uuid4()}))
    if action:
        q = q.where(m.AuditLog.action.like(f"{action}%"))
    if user_email:
        q = q.where(m.AuditLog.user_email.ilike(f"%{user_email}%"))
    if student_id:
        q = q.where(m.AuditLog.student_id == student_id)
    if actor_type:
        q = q.where(m.AuditLog.actor_type == actor_type)
    if before_id:
        q = q.where(m.AuditLog.id < before_id)
    rows = db.scalars(q.order_by(m.AuditLog.id.desc()).limit(limit))
    return [{"id": r.id, "occurred_at": r.occurred_at.isoformat(), "actor_type": r.actor_type, "user": r.user_email,
             "action": r.action, "entity_type": r.entity_type, "entity_id": r.entity_id,
             "student_id": str(r.student_id) if r.student_id else None,
             "institution_id": str(r.institution_id) if r.institution_id else None, "purpose": r.purpose,
             "ip_address": r.ip_address, "details": r.details, "entry_hash": r.entry_hash[:16]} for r in rows]


@router.get("/audit/verify")
def verify(principal: Principal = Depends(require("audit.read")), db: Session = Depends(get_db)):
    """Recompute the tamper-evident hash chain over the whole audit log."""
    return audit.verify_chain(db)


@router.get("/governance/retention")
def retention(principal: Principal = Depends(require("governance.manage")), db: Session = Depends(get_db)):
    policies = db.scalars(select(m.RetentionPolicy).order_by(m.RetentionPolicy.record_type))
    return {
        "policies": [{"id": str(p.id), "record_type": p.record_type, "description": p.description,
                      "trigger_event": p.trigger_event, "retention_years": p.retention_years, "action": p.action,
                      "legal_basis": p.legal_basis} for p in policies],
        "due_for_review": governance.retention_review(db, principal.institutions_for("governance.manage")),
    }


@router.get("/governance/dsr")
def list_dsr(principal: Principal = Depends(require("governance.manage")), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.DataSubjectRequest).order_by(m.DataSubjectRequest.received_on.desc()))
    studs = {s.id: s.child_id for s in db.scalars(select(m.Student))}
    return [{"id": str(r.id), "reference": r.reference, "request_type": r.request_type, "status": r.status,
             "requester_name": r.requester_name, "requester_relationship": r.requester_relationship,
             "child_id": studs.get(r.student_id), "student_id": str(r.student_id) if r.student_id else None,
             "received_on": r.received_on.isoformat(), "due_on": r.due_on.isoformat(),
             "identity_verified": r.identity_verified, "description": r.description, "outcome": r.outcome,
             "overdue": r.status not in {"COMPLETED", "REFUSED"} and r.due_on < datetime.now(UTC).date()} for r in rows]


@router.post("/governance/dsr", status_code=201)
def create_dsr(body: DsrIn, principal: Principal = Depends(require("governance.manage")), db: Session = Depends(get_db)):
    if body.student_id:
        load_student(db, principal, body.student_id)
    d = governance.create_dsr(db, principal, body.model_dump())
    db.commit()
    return {"id": str(d.id), "reference": d.reference, "due_on": d.due_on.isoformat()}


@router.patch("/governance/dsr/{dsr_id}")
def update_dsr(dsr_id: str, body: DsrUpdateIn, principal: Principal = Depends(require("governance.manage")),
               db: Session = Depends(get_db)):
    d = get_or_404(db, m.DataSubjectRequest, dsr_id)
    governance.update_dsr(db, principal, d, body.model_dump(exclude_unset=True))
    db.commit()
    return {"ok": True}


@router.get("/governance/dsr/{dsr_id}/subject-access-export")
def sar_export(dsr_id: str, principal: Principal = Depends(require("governance.manage")), db: Session = Depends(get_db)):
    d = get_or_404(db, m.DataSubjectRequest, dsr_id)
    if d.request_type not in {"ACCESS", "PORTABILITY"} or not d.student_id:
        raise HTTPException(400, "Only access/portability requests linked to a child can be exported")
    if not d.identity_verified:
        raise HTTPException(409, "Verify the requester's identity first")
    s = load_student(db, principal, d.student_id)
    out = governance.subject_access_export(db, principal, s, d)
    db.commit()
    return out


@router.get("/governance/access-review")
def access_review(principal: Principal = Depends(require("admin.users")), db: Session = Depends(get_db)):
    return governance.access_review(db)


@router.post("/governance/access-review/{user_id}/confirm")
def confirm_review(user_id: str, principal: Principal = Depends(require("admin.users")), db: Session = Depends(get_db)):
    u = get_or_404(db, m.User, user_id, "User")
    u.last_access_review_at = datetime.now(UTC)
    audit.record(db, principal, "governance.access_review_confirmed", "user", u.id)
    db.commit()
    return {"ok": True}

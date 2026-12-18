"""Parents & guardians, and educational support records."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.api.students import load_student
from app.core.db import get_db
from app.schemas import (
    EndRelationshipIn,
    GuardianUpdateIn,
    LinkGuardianIn,
    RelationshipUpdateIn,
    SupportPlanIn,
    SupportRecordIn,
    SupportUpdateIn,
)
from app.security.access import Principal, student_institutions
from app.services import audit
from app.services import guardians as gs
from app.services.common import get_or_404

router = APIRouter(tags=["Parents & guardians", "Educational support"])


# ---- guardians -----------------------------------------------------------------------------
def _guardian_visible(db: Session, principal: Principal, guardian_id: uuid.UUID, perm: str) -> None:
    scope = principal.institutions_for(perm)
    if scope is None:
        return
    linked = select(m.StudentGuardianRelationship.student_id).where(m.StudentGuardianRelationship.guardian_id == guardian_id)
    ok = db.scalar(select(m.Enrolment.id).where(m.Enrolment.student_id.in_(linked),
                                                m.Enrolment.institution_id.in_(scope or {uuid.uuid4()})).limit(1))
    if not ok:
        raise HTTPException(404, "Guardian not found")


@router.get("/guardians")
def search_guardians(q: str | None = None, limit: int = Query(100, le=300),
                     principal: Principal = Depends(require("guardian.read")), db: Session = Depends(get_db)):
    scope = principal.institutions_for("guardian.read")
    query = select(m.ParentGuardian)
    if scope is not None:
        query = query.where(m.ParentGuardian.id.in_(
            select(m.StudentGuardianRelationship.guardian_id).join(
                m.Enrolment, m.Enrolment.student_id == m.StudentGuardianRelationship.student_id)
            .where(m.Enrolment.institution_id.in_(scope or {uuid.uuid4()}))))
    if q:
        like = f"%{q.lower()}%"
        query = query.where(or_(func.lower(m.ParentGuardian.surname).like(like),
                                func.lower(m.ParentGuardian.first_name).like(like),
                                func.lower(m.ParentGuardian.email).like(like), m.ParentGuardian.phone_primary.like(like)))
    rows = db.scalars(query.order_by(m.ParentGuardian.surname, m.ParentGuardian.first_name).limit(limit)).all()
    counts = dict(db.execute(select(m.StudentGuardianRelationship.guardian_id, func.count())
                             .where(m.StudentGuardianRelationship.guardian_id.in_([g.id for g in rows]),
                                    m.StudentGuardianRelationship.valid_to.is_(None))
                             .group_by(m.StudentGuardianRelationship.guardian_id)).all())
    return [{"id": str(g.id), "name": f"{g.title + ' ' if g.title else ''}{g.first_name} {g.surname}",
             "email": g.email, "phone_primary": g.phone_primary, "town": g.town,
             "preferred_contact_method": g.preferred_contact_method, "children": counts.get(g.id, 0),
             "is_demo": g.is_demo} for g in rows]


@router.get("/guardians/{guardian_id}")
def get_guardian(guardian_id: str, principal: Principal = Depends(require("guardian.read")), db: Session = Depends(get_db)):
    g = get_or_404(db, m.ParentGuardian, guardian_id, "Guardian")
    _guardian_visible(db, principal, g.id, "guardian.read")
    out = {k: getattr(g, k) for k in gs.GUARDIAN_FIELDS}
    out.update({"id": str(g.id), "is_demo": g.is_demo, "children": gs.children_of(db, g.id)})
    return out


@router.patch("/guardians/{guardian_id}")
def update_guardian(guardian_id: str, body: GuardianUpdateIn, principal: Principal = Depends(require("guardian.manage")),
                    db: Session = Depends(get_db)):
    g = get_or_404(db, m.ParentGuardian, guardian_id, "Guardian")
    _guardian_visible(db, principal, g.id, "guardian.manage")
    gs.update_guardian(db, principal, g, body.model_dump(exclude_unset=True))
    db.commit()
    return {"ok": True}


@router.post("/students/{student_id}/guardians", status_code=201)
def link_guardian(student_id: str, body: LinkGuardianIn, principal: Principal = Depends(require("guardian.manage")),
                  db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "guardian.manage")
    if body.guardian_id:
        g = get_or_404(db, m.ParentGuardian, body.guardian_id, "Guardian")
    elif body.guardian:
        g = gs.find_existing(db, body.guardian.model_dump()) or gs.create_guardian(db, principal, body.guardian.model_dump(),
                                                                                    is_demo=s.is_demo)
    else:
        raise HTTPException(400, "Provide guardian_id or new guardian details")
    data = body.model_dump(include=set(gs.REL_FIELDS))
    if (data.get("contact_restrictions") or data.get("legal_order_note")) and not principal.has("guardian.read_sensitive"):
        raise HTTPException(403, "Recording contact restrictions requires guardian.read_sensitive")
    rel = gs.link(db, principal, s, g, data, body.valid_from)
    db.commit()
    return {"id": str(rel.id), "guardian_id": str(g.id)}


@router.patch("/guardian-relationships/{rel_id}")
def update_relationship(rel_id: str, body: RelationshipUpdateIn, principal: Principal = Depends(require("guardian.manage")),
                        db: Session = Depends(get_db)):
    rel = get_or_404(db, m.StudentGuardianRelationship, rel_id)
    load_student(db, principal, rel.student_id, "guardian.manage")
    data = body.model_dump(exclude_unset=True)
    if {"contact_restrictions", "legal_order_note"} & set(data) and not principal.has("guardian.read_sensitive"):
        raise HTTPException(403, "Changing contact restrictions requires guardian.read_sensitive")
    gs.update_relationship(db, principal, rel, data)
    db.commit()
    return {"ok": True}


@router.post("/guardian-relationships/{rel_id}/end")
def end_relationship(rel_id: str, body: EndRelationshipIn, principal: Principal = Depends(require("guardian.manage")),
                     db: Session = Depends(get_db)):
    rel = get_or_404(db, m.StudentGuardianRelationship, rel_id)
    load_student(db, principal, rel.student_id, "guardian.manage")
    gs.end_relationship(db, principal, rel, body.end_date, body.reason)
    db.commit()
    return {"ok": True}


# ---- support records (sensitive) -----------------------------------------------------------
def _support_perms(sensitivity: str) -> tuple[str, str]:
    return ("safeguarding.read", "safeguarding.manage") if sensitivity == "SAFEGUARDING" else ("support.read", "support.manage")


@router.get("/students/{student_id}/support")
def list_support(student_id: str, principal: Principal = Depends(require("support.read")), db: Session = Depends(get_db)):
    """Support records visible to this user. Safeguarding-administrative entries require safeguarding.read."""
    s = load_student(db, principal, student_id, "support.read")
    sup_scope = principal.institutions_for("support.read")
    sg_scope = principal.institutions_for("safeguarding.read") if principal.has("safeguarding.read") else set()
    records = db.scalars(select(m.EducationalSupportRecord).where(m.EducationalSupportRecord.student_id == s.id)
                         .order_by(m.EducationalSupportRecord.start_date.desc())).all()
    users = {u.id: u.full_name for u in db.scalars(select(m.User))}
    insts = {i.id: i.name for i in db.scalars(select(m.Institution))}

    def visible(r):
        scope = sg_scope if r.sensitivity == "SAFEGUARDING" else sup_scope
        return scope is None or r.institution_id in scope

    out = [{"id": str(r.id), "category": r.category, "sensitivity": r.sensitivity, "title": r.title,
            "details": r.details, "professional_decision": r.professional_decision, "school": insts[r.institution_id],
            "institution_id": str(r.institution_id), "start_date": r.start_date.isoformat(),
            "end_date": r.end_date.isoformat() if r.end_date else None,
            "review_date": r.review_date.isoformat() if r.review_date else None, "status": r.status,
            "recorded_by": users.get(r.recorded_by_id)} for r in records if visible(r)]
    plans = db.scalars(select(m.SupportPlan).where(m.SupportPlan.student_id == s.id)
                       .order_by(m.SupportPlan.start_date.desc())).all()
    plan_out = [{"id": str(p.id), "plan_type": p.plan_type, "title": p.title, "objectives": p.objectives,
                 "provisions": p.provisions, "owner": users.get(p.owner_id), "start_date": p.start_date.isoformat(),
                 "next_review_date": p.next_review_date.isoformat() if p.next_review_date else None,
                 "status": p.status, "school": insts[p.institution_id]}
                for p in plans if sup_scope is None or p.institution_id in sup_scope]
    audit.record(db, principal, "support.view", "student", s.id, student_id=s.id,
                 details={"records": len(out), "plans": len(plan_out)})
    db.commit()
    return {"records": out, "plans": plan_out, "can_view_safeguarding": principal.has("safeguarding.read")}


@router.post("/students/{student_id}/support", status_code=201)
def add_support(student_id: str, body: SupportRecordIn, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_db)):
    sensitivity = "SAFEGUARDING" if body.category == "SAFEGUARDING_ADMIN" else "SUPPORT"
    _, manage = _support_perms(sensitivity)
    principal.require(manage, body.institution_id)
    s = load_student(db, principal, student_id, "student.read")
    if body.institution_id not in student_institutions(db, s.id):
        raise HTTPException(400, "Child has no enrolment at that school")
    r = m.EducationalSupportRecord(student_id=s.id, sensitivity=sensitivity, recorded_by_id=principal.id,
                                   **body.model_dump())
    db.add(r)
    db.flush()
    audit.record(db, principal, "support.create", "educational_support_record", r.id, student_id=s.id,
                 institution_id=body.institution_id, details={"category": body.category, "sensitivity": sensitivity})
    db.commit()
    return {"id": str(r.id)}


@router.patch("/support-records/{record_id}")
def update_support(record_id: str, body: SupportUpdateIn, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_db)):
    r = get_or_404(db, m.EducationalSupportRecord, record_id)
    _, manage = _support_perms(r.sensitivity)
    principal.require(manage, r.institution_id)
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(r, k, v)
    audit.record(db, principal, "support.update", "educational_support_record", r.id, student_id=r.student_id,
                 institution_id=r.institution_id, details={"fields": sorted(data)})
    db.commit()
    return {"ok": True}


@router.post("/students/{student_id}/support-plans", status_code=201)
def add_plan(student_id: str, body: SupportPlanIn, principal: Principal = Depends(get_principal),
             db: Session = Depends(get_db)):
    principal.require("support.manage", body.institution_id)
    s = load_student(db, principal, student_id, "student.read")
    p = m.SupportPlan(student_id=s.id, owner_id=principal.id, status="ACTIVE", **body.model_dump())
    db.add(p)
    db.flush()
    audit.record(db, principal, "support.plan_create", "support_plan", p.id, student_id=s.id,
                 institution_id=body.institution_id)
    db.commit()
    return {"id": str(p.id)}

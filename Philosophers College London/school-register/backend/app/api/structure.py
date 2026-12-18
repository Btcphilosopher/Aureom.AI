"""Academic years, terms, year groups, classes, teacher assignments and progression."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.core.db import get_db
from app.schemas import (
    AcademicYearIn,
    ApplyRunIn,
    ClassIn,
    ClassUpdateIn,
    ProgressionDecisionIn,
    ProgressionRunIn,
    TeacherAssignmentIn,
    TermIn,
    YearGroupIn,
)
from app.security.access import Principal
from app.services import academic_years as ay
from app.services import audit
from app.services.common import conflict, get_or_404

router = APIRouter(tags=["Academic years, year groups & classes"])


def _check(principal: Principal, perm: str, institution_id: uuid.UUID) -> None:
    if not principal.can_at(perm, institution_id):
        raise HTTPException(403, f"Missing permission: {perm}")


def _year_out(db: Session, y: m.AcademicYear) -> dict:
    terms = db.scalars(select(m.Term).where(m.Term.academic_year_id == y.id).order_by(m.Term.start_date))
    pupils = db.scalar(select(func.count(func.distinct(m.ClassMembership.student_id))).where(
        m.ClassMembership.academic_year_id == y.id))
    return {"id": str(y.id), "institution_id": str(y.institution_id), "label": y.label,
            "start_date": y.start_date.isoformat(), "end_date": y.end_date.isoformat(), "status": y.status,
            "pupils": pupils,
            "terms": [{"id": str(t.id), "name": t.name, "term_type": t.term_type, "start_date": t.start_date.isoformat(),
                       "end_date": t.end_date.isoformat()} for t in terms]}


@router.get("/academic-years")
def list_years(institution_id: uuid.UUID, principal: Principal = Depends(require("register.read")),
               db: Session = Depends(get_db)):
    _check(principal, "register.read", institution_id)
    years = db.scalars(select(m.AcademicYear).where(m.AcademicYear.institution_id == institution_id)
                       .order_by(m.AcademicYear.start_date.desc()))
    return [_year_out(db, y) for y in years]


@router.post("/academic-years", status_code=201)
def create_year(body: AcademicYearIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    _check(principal, "academic_year.manage", body.institution_id)
    y = ay.create_academic_year(db, principal, body.institution_id, body.label, body.start_date, body.end_date,
                                [t.model_dump() for t in body.terms] if body.terms else None,
                                body.copy_classes_from, body.make_current)
    db.commit()
    return _year_out(db, y)


@router.post("/academic-years/{year_id}/set-current")
def set_current(year_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    y = get_or_404(db, m.AcademicYear, year_id)
    _check(principal, "academic_year.manage", y.institution_id)
    ay.set_current(db, principal, y)
    db.commit()
    return _year_out(db, y)


@router.post("/academic-years/{year_id}/terms", status_code=201)
def add_term(year_id: str, body: TermIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    y = get_or_404(db, m.AcademicYear, year_id)
    _check(principal, "academic_year.manage", y.institution_id)
    if not (y.start_date <= body.start_date <= body.end_date <= y.end_date):
        raise HTTPException(400, "Term must fall within the academic year")
    t = m.Term(academic_year_id=y.id, **body.model_dump())
    db.add(t)
    audit.record(db, principal, "academic_year.term_add", "term", None, institution_id=y.institution_id,
                 details={"name": body.name})
    db.commit()
    return _year_out(db, y)


@router.delete("/terms/{term_id}")
def delete_term(term_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = get_or_404(db, m.Term, term_id)
    y = db.get(m.AcademicYear, t.academic_year_id)
    _check(principal, "academic_year.manage", y.institution_id)
    if db.scalar(select(m.AttendanceRecord.id).where(m.AttendanceRecord.term_id == t.id).limit(1)):
        raise conflict("Term has attendance recorded against it")
    db.delete(t)
    audit.record(db, principal, "academic_year.term_delete", "term", term_id, institution_id=y.institution_id)
    db.commit()
    return {"ok": True}


@router.get("/year-groups")
def list_year_groups(institution_id: uuid.UUID, principal: Principal = Depends(require("register.read")),
                     db: Session = Depends(get_db)):
    _check(principal, "register.read", institution_id)
    rows = db.scalars(select(m.YearGroup).where(m.YearGroup.institution_id == institution_id).order_by(m.YearGroup.ordinal))
    return [{"id": str(y.id), "code": y.code, "name": y.name, "ordinal": y.ordinal, "phase": y.phase,
             "is_final": y.is_final} for y in rows]


@router.post("/year-groups", status_code=201)
def create_year_group(body: YearGroupIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    _check(principal, "academic_year.manage", body.institution_id)
    if db.scalar(select(m.YearGroup.id).where(m.YearGroup.institution_id == body.institution_id,
                                              (m.YearGroup.code == body.code) | (m.YearGroup.ordinal == body.ordinal))):
        raise conflict("Year group code or position already used")
    yg = m.YearGroup(**body.model_dump())
    db.add(yg)
    db.flush()
    audit.record(db, principal, "year_group.create", "year_group", yg.id, institution_id=body.institution_id)
    db.commit()
    return {"id": str(yg.id)}


@router.get("/classes")
def list_classes(academic_year_id: uuid.UUID, principal: Principal = Depends(require("register.read")),
                 db: Session = Depends(get_db)):
    y = get_or_404(db, m.AcademicYear, academic_year_id)
    _check(principal, "register.read", y.institution_id)
    return ay.class_list(db, y.id)


@router.post("/classes", status_code=201)
def create_class(body: ClassIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    y = get_or_404(db, m.AcademicYear, body.academic_year_id)
    yg = get_or_404(db, m.YearGroup, body.year_group_id)
    _check(principal, "academic_year.manage", y.institution_id)
    if yg.institution_id != y.institution_id:
        raise HTTPException(400, "Year group belongs to another school")
    if db.scalar(select(m.SchoolClass.id).where(m.SchoolClass.academic_year_id == y.id,
                                                m.SchoolClass.year_group_id == yg.id, m.SchoolClass.name == body.name)):
        raise conflict("A class with that name already exists in this year group")
    c = m.SchoolClass(institution_id=y.institution_id, **body.model_dump())
    db.add(c)
    db.flush()
    audit.record(db, principal, "class.create", "class", c.id, institution_id=y.institution_id,
                 details={"name": c.name, "year_group": yg.name})
    db.commit()
    return {"id": str(c.id)}


@router.patch("/classes/{class_id}")
def update_class(class_id: str, body: ClassUpdateIn, principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_db)):
    c = get_or_404(db, m.SchoolClass, class_id, "Class")
    _check(principal, "academic_year.manage", c.institution_id)
    data = body.model_dump(exclude_unset=True)
    if "capacity" in data:
        from app.services.students import class_occupancy

        if data["capacity"] < class_occupancy(db, c.id):
            raise conflict("Capacity cannot be below current occupancy")
    for k, v in data.items():
        setattr(c, k, v)
    audit.record(db, principal, "class.update", "class", c.id, institution_id=c.institution_id, details=data)
    db.commit()
    return {"ok": True}


@router.get("/classes/{class_id}/members")
def class_members(class_id: str, principal: Principal = Depends(require("register.read")), db: Session = Depends(get_db)):
    c = get_or_404(db, m.SchoolClass, class_id, "Class")
    _check(principal, "register.read", c.institution_id)
    rows = db.execute(select(m.ClassMembership, m.Student).join(m.Student, m.Student.id == m.ClassMembership.student_id)
                      .where(m.ClassMembership.class_id == c.id).order_by(m.Student.legal_surname)).all()
    return [{"student_id": str(s.id), "child_id": s.child_id, "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}",
             "start_date": mem.start_date.isoformat(), "end_date": mem.end_date.isoformat() if mem.end_date else None,
             "status": mem.status, "placement_reason": mem.placement_reason} for mem, s in rows]


@router.post("/classes/{class_id}/teachers", status_code=201)
def assign_teacher(class_id: str, body: TeacherAssignmentIn, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_db)):
    c = get_or_404(db, m.SchoolClass, class_id, "Class")
    _check(principal, "academic_year.manage", c.institution_id)
    get_or_404(db, m.User, body.user_id, "User")
    if db.scalar(select(m.TeacherAssignment.id).where(m.TeacherAssignment.class_id == c.id,
                                                      m.TeacherAssignment.user_id == body.user_id,
                                                      m.TeacherAssignment.role == body.role)):
        raise conflict("Already assigned")
    ta = m.TeacherAssignment(class_id=c.id, user_id=body.user_id, role=body.role)
    db.add(ta)
    db.flush()
    audit.record(db, principal, "class.teacher_assign", "teacher_assignment", ta.id, institution_id=c.institution_id)
    db.commit()
    return {"id": str(ta.id)}


@router.delete("/teacher-assignments/{assignment_id}")
def unassign_teacher(assignment_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    ta = get_or_404(db, m.TeacherAssignment, assignment_id)
    c = db.get(m.SchoolClass, ta.class_id)
    _check(principal, "academic_year.manage", c.institution_id)
    db.delete(ta)
    audit.record(db, principal, "class.teacher_unassign", "teacher_assignment", assignment_id,
                 institution_id=c.institution_id)
    db.commit()
    return {"ok": True}


@router.get("/teachers")
def list_teachers(institution_id: uuid.UUID, principal: Principal = Depends(require("register.read")),
                  db: Session = Depends(get_db)):
    _check(principal, "register.read", institution_id)
    rows = db.scalars(select(m.User).join(m.UserRoleAssignment, m.UserRoleAssignment.user_id == m.User.id)
                      .join(m.Role).where(m.UserRoleAssignment.institution_id == institution_id,
                                          m.Role.code.in_(["TEACHER", "SENCO", "DSL", "SCHOOL_ADMIN"]))
                      .distinct().order_by(m.User.full_name))
    return [{"id": str(u.id), "name": u.full_name, "job_title": u.job_title} for u in rows]


# ---- progression ---------------------------------------------------------------------------
@router.get("/progression-runs")
def list_runs(institution_id: uuid.UUID, principal: Principal = Depends(require("register.read")),
              db: Session = Depends(get_db)):
    _check(principal, "register.read", institution_id)
    runs = db.scalars(select(m.ProgressionRun).where(m.ProgressionRun.institution_id == institution_id)
                      .order_by(m.ProgressionRun.created_at.desc()))
    years = {y.id: y.label for y in db.scalars(select(m.AcademicYear).where(m.AcademicYear.institution_id == institution_id))}
    return [{"id": str(r.id), "status": r.status, "from_year": years.get(r.from_academic_year_id),
             "to_year": years.get(r.to_academic_year_id), "created_at": r.created_at.isoformat(),
             "applied_at": r.applied_at.isoformat() if r.applied_at else None} for r in runs]


@router.post("/progression-runs", status_code=201)
def create_run(body: ProgressionRunIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    fy = get_or_404(db, m.AcademicYear, body.from_academic_year_id)
    ty = get_or_404(db, m.AcademicYear, body.to_academic_year_id)
    _check(principal, "progression.approve", fy.institution_id)
    run = ay.create_progression_run(db, principal, fy, ty)
    db.commit()
    return ay.progression_overview(db, run)


@router.get("/progression-runs/{run_id}")
def get_run(run_id: str, principal: Principal = Depends(require("register.read")), db: Session = Depends(get_db)):
    run = get_or_404(db, m.ProgressionRun, run_id)
    _check(principal, "register.read", run.institution_id)
    return ay.progression_overview(db, run)


@router.patch("/progression-decisions/{decision_id}")
def update_decision(decision_id: str, body: ProgressionDecisionIn, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_db)):
    d = get_or_404(db, m.ProgressionDecision, decision_id)
    run = db.get(m.ProgressionRun, d.run_id)
    _check(principal, "progression.approve", run.institution_id)
    ay.update_decision(db, principal, d, body.outcome, body.target_class_id, body.note)
    db.commit()
    return ay.progression_overview(db, run)


@router.post("/progression-runs/{run_id}/approve")
def approve_run(run_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    run = get_or_404(db, m.ProgressionRun, run_id)
    _check(principal, "progression.approve", run.institution_id)
    ay.approve_run(db, principal, run)
    db.commit()
    return ay.progression_overview(db, run)


@router.post("/progression-runs/{run_id}/apply")
def apply_run(run_id: str, body: ApplyRunIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    run = get_or_404(db, m.ProgressionRun, run_id)
    _check(principal, "progression.approve", run.institution_id)
    counts = ay.apply_run(db, principal, run, body.make_target_current)
    db.commit()
    return {"counts": counts, **ay.progression_overview(db, run)}


@router.post("/progression-runs/{run_id}/cancel")
def cancel_run(run_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    run = get_or_404(db, m.ProgressionRun, run_id)
    _check(principal, "progression.approve", run.institution_id)
    if run.status == "APPLIED":
        raise conflict("Applied runs cannot be cancelled")
    run.status = "CANCELLED"
    audit.record(db, principal, "progression.cancelled", "progression_run", run.id, institution_id=run.institution_id)
    db.commit()
    return {"ok": True}

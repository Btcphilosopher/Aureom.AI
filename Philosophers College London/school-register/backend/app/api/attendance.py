from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.core.db import get_db
from app.schemas import AttendanceCodeIn, RegisterIn
from app.security.access import Principal
from app.services import attendance as att
from app.services import stats
from app.services.common import get_or_404

router = APIRouter(prefix="/attendance", tags=["Attendance"])


@router.get("/codes")
def codes(institution_id: uuid.UUID | None = None, principal: Principal = Depends(require("attendance.read")),
          db: Session = Depends(get_db)):
    return [{"id": str(c.id), "code": c.code, "label": c.label, "category": c.category,
             "counts_as_present": c.counts_as_present, "counts_as_possible": c.counts_as_possible,
             "institution_specific": c.institution_id is not None} for c in att.codes_for(db, institution_id)]


@router.post("/codes", status_code=201)
def create_code(body: AttendanceCodeIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if body.institution_id:
        principal.require("academic_year.manage", body.institution_id)
    else:
        principal.require("admin.institutions")
    c = att.create_code(db, principal, body.institution_id, body.model_dump(exclude={"institution_id"}))
    db.commit()
    return {"id": str(c.id)}


@router.get("/classes/{class_id}/register")
def get_class_register(class_id: str, on: date, session: str = "AM",
                       principal: Principal = Depends(require("attendance.read")), db: Session = Depends(get_db)):
    c = get_or_404(db, m.SchoolClass, class_id, "Class")
    principal.require("attendance.read", c.institution_id)
    out = att.class_register(db, c, on, session)
    out["can_record"] = principal.can_at("attendance.record", c.institution_id)
    return out


@router.post("/classes/{class_id}/register")
def save_class_register(class_id: str, body: RegisterIn, principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_db)):
    c = get_or_404(db, m.SchoolClass, class_id, "Class")
    principal.require("attendance.record", c.institution_id)
    saved = att.record_marks(db, principal, c, body.date, body.session, [x.model_dump() for x in body.marks])
    db.commit()
    return {"saved": saved, **att.class_register(db, c, body.date, body.session)}


@router.get("/overview")
def overview(institution_id: uuid.UUID, on: date | None = None, principal: Principal = Depends(require("attendance.read")),
             db: Session = Depends(get_db)):
    """Class attendance dashboard for a day: completion and rates per class/session."""
    principal.require("attendance.read", institution_id)
    on = on or date.today()
    year = db.scalar(select(m.AcademicYear).where(m.AcademicYear.institution_id == institution_id,
                                                  m.AcademicYear.start_date <= on, m.AcademicYear.end_date >= on))
    if year is None:
        return {"date": on.isoformat(), "classes": [], "academic_year": None}
    classes = db.scalars(select(m.SchoolClass).where(m.SchoolClass.academic_year_id == year.id)).all()
    out = []
    for c in sorted(classes, key=lambda c: (c.year_group.ordinal, c.name)):
        row = {"class_id": str(c.id), "class_name": c.name, "year_group": c.year_group.name}
        for sess in ("AM", "PM"):
            reg = att.class_register(db, c, on, sess)
            marked = sum(1 for r in reg["rows"] if r["code"])
            s = att.summary(db, m.AttendanceRecord.class_id == c.id, m.AttendanceRecord.date == on,
                            m.AttendanceRecord.session == sess)
            row[sess] = {"pupils": len(reg["rows"]), "marked": marked, "complete": reg["complete"],
                         "attendance_pct": s["attendance_pct"], "late": s["late"]}
        out.append(row)
    return {"date": on.isoformat(), "academic_year": year.label, "classes": out,
            "school_day": att.summary(db, m.AttendanceRecord.institution_id == institution_id,
                                      m.AttendanceRecord.date == on)}


@router.get("/report")
def report(institution_id: uuid.UUID, academic_year_id: uuid.UUID | None = None, term_id: uuid.UUID | None = None,
           year_group_id: uuid.UUID | None = None, class_id: uuid.UUID | None = None,
           principal: Principal = Depends(require("attendance.read")), db: Session = Depends(get_db)):
    principal.require("attendance.read", institution_id)
    year_ids = [academic_year_id] if academic_year_id else stats.current_year_ids(db, {institution_id})
    if not year_ids:
        raise HTTPException(404, "No academic year")
    return stats.attendance_report(db, year_ids, term_id, year_group_id, class_id)


@router.get("/patterns")
def patterns(institution_id: uuid.UUID, principal: Principal = Depends(require("attendance.read")),
             db: Session = Depends(get_db)):
    """Attendance-data patterns flagged for human review (not judgements)."""
    principal.require("attendance.read", institution_id)
    return att.pattern_flags(db, {institution_id}, stats.current_year_ids(db, {institution_id}))

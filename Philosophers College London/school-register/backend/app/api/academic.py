from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.api.students import load_student
from app.core.db import get_db
from app.schemas import (
    AchievementIn,
    AssessmentIn,
    AssessmentUpdateIn,
    ExamResultIn,
    ExamSystemImportIn,
    ReportIn,
    ReportUpdateIn,
    SubjectIn,
)
from app.security.access import Principal
from app.services import academic, audit
from app.services.child_id import normalise_child_id
from app.services.common import get_or_404

router = APIRouter(tags=["Academic records"])


@router.get("/subjects")
def subjects(institution_id: uuid.UUID, principal: Principal = Depends(require("academic.read")),
             db: Session = Depends(get_db)):
    principal.require("academic.read", institution_id)
    rows = db.scalars(select(m.AcademicSubject).where(m.AcademicSubject.institution_id == institution_id)
                      .order_by(m.AcademicSubject.name))
    return [{"id": str(s.id), "code": s.code, "name": s.name, "area": s.area} for s in rows]


@router.post("/subjects", status_code=201)
def create_subject(body: SubjectIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    principal.require("academic_year.manage", body.institution_id)
    s = m.AcademicSubject(**body.model_dump())
    db.add(s)
    db.flush()
    audit.record(db, principal, "subject.create", "academic_subject", s.id, institution_id=body.institution_id)
    db.commit()
    return {"id": str(s.id)}


@router.post("/students/{student_id}/assessments", status_code=201)
def add_assessment(student_id: str, body: AssessmentIn, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "academic.read")
    rec = academic.add_assessment(db, principal, s, body.institution_id, body.model_dump(exclude={"institution_id"}))
    db.commit()
    return {"id": str(rec.id)}


@router.patch("/assessments/{assessment_id}")
def update_assessment(assessment_id: str, body: AssessmentUpdateIn, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_db)):
    rec = get_or_404(db, m.AssessmentRecord, assessment_id)
    academic.update_assessment(db, principal, rec, body.model_dump(exclude_unset=True))
    db.commit()
    return {"ok": True}


@router.post("/students/{student_id}/examinations", status_code=201)
def add_exam(student_id: str, body: ExamResultIn, principal: Principal = Depends(get_principal),
             db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "academic.read")
    rec = academic.add_exam_result(db, principal, s, body.institution_id, body.model_dump(exclude={"institution_id"}))
    db.commit()
    return {"id": str(rec.id)}


@router.post("/integrations/pcl-exam-system/results")
def import_exam_results(body: ExamSystemImportIn, principal: Principal = Depends(get_principal),
                        db: Session = Depends(get_db)):
    """Integration point for the Philosopher's College London Examination Setter & Management System.

    Results are matched by Child ID + institution code and are idempotent on `external_reference`.
    The calling service account needs academic.record at each institution.
    """
    out = []
    insts = {i.code: i for i in db.scalars(select(m.Institution))}
    for r in body.results:
        inst = insts.get(r.institution_code)
        cid = normalise_child_id(r.child_id) or r.child_id.strip().upper()
        s = db.scalar(select(m.Student).where(m.Student.child_id == cid))
        if s is not None and s.status == "MERGED":
            s = db.get(m.Student, s.merged_into_id)
        if inst is None or s is None:
            out.append({"external_reference": r.external_reference, "status": "UNMATCHED"})
            continue
        if not principal.can_at("academic.record", inst.id):
            out.append({"external_reference": r.external_reference, "status": "FORBIDDEN"})
            continue
        try:
            rec = academic.add_exam_result(db, principal, s, inst.id, r.model_dump(exclude={"child_id", "institution_code"}),
                                           source="PCL_EXAM_SYSTEM")
            out.append({"external_reference": r.external_reference, "status": "STORED", "id": str(rec.id)})
        except HTTPException as e:
            out.append({"external_reference": r.external_reference, "status": "REJECTED", "detail": e.detail})
    db.commit()
    return {"results": out}


@router.post("/students/{student_id}/reports", status_code=201)
def create_report(student_id: str, body: ReportIn, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "academic.read")
    rep = academic.create_report(db, principal, s, body.institution_id, body.model_dump(exclude={"institution_id"}))
    db.commit()
    return {"id": str(rep.id)}


@router.patch("/reports/{report_id}")
def update_report(report_id: str, body: ReportUpdateIn, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_db)):
    rep = get_or_404(db, m.AcademicReport, report_id)
    academic.update_report(db, principal, rep, body.model_dump(exclude_unset=True))
    db.commit()
    return {"ok": True}


@router.post("/reports/{report_id}/publish")
def publish_report(report_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rep = get_or_404(db, m.AcademicReport, report_id)
    academic.publish_report(db, principal, rep)
    db.commit()
    return {"ok": True}


@router.post("/students/{student_id}/achievements", status_code=201)
def add_achievement(student_id: str, body: AchievementIn, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "academic.read")
    a = academic.add_achievement(db, principal, s, body.institution_id, body.model_dump(exclude={"institution_id"}))
    db.commit()
    return {"id": str(a.id)}

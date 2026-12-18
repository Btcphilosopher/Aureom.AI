"""Academic records: assessments, examination results, reports, achievements and transcripts."""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.security.access import ensure_can_record
from app.services import attendance as att
from app.services import audit
from app.services.common import bad_request, conflict


def _enrolment_for(db: Session, student_id: uuid.UUID, institution_id: uuid.UUID, on: date,
                   grace_days: int = 0) -> m.Enrolment:
    """Enrolment covering `on`. `grace_days` allows results issued shortly after a pupil left (e.g. August exams)."""
    e = db.scalar(select(m.Enrolment).where(
        m.Enrolment.student_id == student_id, m.Enrolment.institution_id == institution_id,
        m.Enrolment.start_date <= on,
        (m.Enrolment.end_date.is_(None)) | (m.Enrolment.end_date >= on - timedelta(days=grace_days)),
    ).order_by(m.Enrolment.start_date.desc()))
    if e is None:
        raise bad_request("The child was not enrolled at this school on that date")
    return e


def _year_for(db: Session, institution_id: uuid.UUID, on: date, latest_started: bool = False) -> m.AcademicYear:
    q = select(m.AcademicYear).where(m.AcademicYear.institution_id == institution_id, m.AcademicYear.start_date <= on)
    if not latest_started:
        q = q.where(m.AcademicYear.end_date >= on)
    y = db.scalar(q.order_by(m.AcademicYear.start_date.desc()).limit(1))
    if y is None:
        raise bad_request("No academic year covers that date")
    return y


def _term_for(db: Session, year_id: uuid.UUID, on: date) -> uuid.UUID | None:
    return db.scalar(select(m.Term.id).where(
        m.Term.academic_year_id == year_id, m.Term.start_date <= on, m.Term.end_date >= on, m.Term.term_type == "TERM"))


def _check_score(score, max_score) -> None:
    if score is not None and max_score is not None and float(score) > float(max_score):
        raise bad_request("Score cannot exceed the maximum score")
    if score is not None and float(score) < 0:
        raise bad_request("Score cannot be negative")


def add_assessment(db: Session, principal, student: m.Student, institution_id: uuid.UUID,
                   data: dict[str, Any]) -> m.AssessmentRecord:
    ensure_can_record(db, principal, "academic.record", student.id, institution_id)
    _check_score(data.get("score"), data.get("max_score"))
    on = data["assessed_on"]
    if on > date.today():
        raise bad_request("Assessment date cannot be in the future")
    subject = db.get(m.AcademicSubject, data["subject_id"])
    if subject is None or subject.institution_id != institution_id:
        raise bad_request("Subject not found for this school")
    enrolment = _enrolment_for(db, student.id, institution_id, on)
    year = _year_for(db, institution_id, on)
    rec = m.AssessmentRecord(
        student_id=student.id, enrolment_id=enrolment.id, institution_id=institution_id, academic_year_id=year.id,
        term_id=_term_for(db, year.id, on), subject_id=subject.id, assessment_type=data["assessment_type"],
        title=data["title"], assessed_on=on, score=data.get("score"), max_score=data.get("max_score"),
        grade=data.get("grade"), attainment=data.get("attainment"), comment=data.get("comment"),
        recorded_by_id=principal.id,
    )
    db.add(rec)
    db.flush()
    audit.record(db, principal, "academic.assessment_add", "assessment_record", rec.id, student_id=student.id,
                 institution_id=institution_id, details={"subject": subject.code, "title": rec.title})
    return rec


def update_assessment(db: Session, principal, rec: m.AssessmentRecord, data: dict[str, Any]) -> None:
    ensure_can_record(db, principal, "academic.record", rec.student_id, rec.institution_id)
    _check_score(data.get("score", rec.score), data.get("max_score", rec.max_score))
    before = {k: str(getattr(rec, k)) for k in data}
    for k in ["score", "max_score", "grade", "attainment", "comment", "title"]:
        if k in data:
            setattr(rec, k, data[k])
    audit.record(db, principal, "academic.assessment_update", "assessment_record", rec.id, student_id=rec.student_id,
                 institution_id=rec.institution_id, details={"before": before, "after": {k: str(v) for k, v in data.items()}})


def add_exam_result(db: Session, principal, student: m.Student, institution_id: uuid.UUID, data: dict[str, Any],
                    source: str = "MANUAL") -> m.ExaminationResult:
    on = data.get("awarded_on") or date.today()
    if source == "MANUAL":
        ensure_can_record(db, principal, "academic.record", student.id, institution_id)
    if data.get("external_reference"):
        existing = db.scalar(select(m.ExaminationResult).where(
            m.ExaminationResult.source == source, m.ExaminationResult.external_reference == data["external_reference"]))
        if existing:
            if existing.student_id != student.id:
                raise conflict("External reference already belongs to another pupil")
            existing.grade = data["grade"]
            existing.points = data.get("points")
            audit.record(db, principal, "academic.exam_update", "examination_result", existing.id,
                         student_id=student.id, institution_id=institution_id, details={"source": source})
            return existing
    # Results are often issued after the pupil has left (summer series), so allow a grace period.
    enrolment = _enrolment_for(db, student.id, institution_id, min(on, date.today()), grace_days=120)
    year = _year_for(db, institution_id, min(on, date.today(), enrolment.end_date or on), latest_started=True)
    rec = m.ExaminationResult(
        student_id=student.id, enrolment_id=enrolment.id, institution_id=institution_id, academic_year_id=year.id,
        subject_id=data.get("subject_id"), qualification=data["qualification"], awarding_body=data.get("awarding_body"),
        series=data["series"], subject_title=data["subject_title"], grade=data["grade"], points=data.get("points"),
        awarded_on=data.get("awarded_on"), certificate_number=data.get("certificate_number"), source=source,
        external_reference=data.get("external_reference"), verified=source != "MANUAL",
        recorded_by_id=principal.id if principal else None,
    )
    db.add(rec)
    db.flush()
    audit.record(db, principal, "academic.exam_add", "examination_result", rec.id, student_id=student.id,
                 institution_id=institution_id, details={"qualification": rec.qualification, "source": source})
    return rec


def create_report(db: Session, principal, student: m.Student, institution_id: uuid.UUID,
                  data: dict[str, Any]) -> m.AcademicReport:
    ensure_can_record(db, principal, "academic.record", student.id, institution_id)
    year = db.get(m.AcademicYear, data["academic_year_id"])
    if year is None or year.institution_id != institution_id:
        raise bad_request("Academic year not found for this school")
    on = min(year.end_date, date.today())
    enrolment = db.scalar(select(m.Enrolment).where(
        m.Enrolment.student_id == student.id, m.Enrolment.institution_id == institution_id,
        m.Enrolment.start_date <= year.end_date,
        (m.Enrolment.end_date.is_(None)) | (m.Enrolment.end_date >= year.start_date),
    ))
    if enrolment is None:
        raise bad_request("The child was not enrolled at this school during that year")
    rep = m.AcademicReport(
        student_id=student.id, enrolment_id=enrolment.id, institution_id=institution_id, academic_year_id=year.id,
        term_id=data.get("term_id") or _term_for(db, year.id, on), report_type=data["report_type"],
        title=data["title"], class_teacher_comment=data.get("class_teacher_comment"),
        headteacher_comment=data.get("headteacher_comment"), subject_comments=data.get("subject_comments") or [],
        attendance_summary=att.summary(db, m.AttendanceRecord.student_id == student.id,
                                       m.AttendanceRecord.academic_year_id == year.id),
        status="DRAFT", author_id=principal.id,
    )
    db.add(rep)
    db.flush()
    audit.record(db, principal, "academic.report_create", "academic_report", rep.id, student_id=student.id,
                 institution_id=institution_id, details={"title": rep.title})
    return rep


def update_report(db: Session, principal, rep: m.AcademicReport, data: dict[str, Any]) -> None:
    if rep.status != "DRAFT":
        raise conflict("Published reports cannot be edited; create a new version")
    ensure_can_record(db, principal, "academic.record", rep.student_id, rep.institution_id)
    for k in ["title", "class_teacher_comment", "headteacher_comment", "subject_comments"]:
        if k in data:
            setattr(rep, k, data[k])
    audit.record(db, principal, "academic.report_update", "academic_report", rep.id, student_id=rep.student_id,
                 institution_id=rep.institution_id)


def publish_report(db: Session, principal, rep: m.AcademicReport) -> None:
    principal.require("reports.publish", rep.institution_id)
    if rep.status != "DRAFT":
        raise conflict("Report is not a draft")
    rep.status = "PUBLISHED"
    rep.published_at = datetime.now(UTC)
    rep.published_by_id = principal.id
    audit.record(db, principal, "academic.report_publish", "academic_report", rep.id, student_id=rep.student_id,
                 institution_id=rep.institution_id)


def add_achievement(db: Session, principal, student: m.Student, institution_id: uuid.UUID,
                    data: dict[str, Any]) -> m.Achievement:
    ensure_can_record(db, principal, "academic.record", student.id, institution_id)
    year = db.scalar(select(m.AcademicYear).where(
        m.AcademicYear.institution_id == institution_id, m.AcademicYear.start_date <= data["awarded_on"],
        m.AcademicYear.end_date >= data["awarded_on"]))
    a = m.Achievement(student_id=student.id, institution_id=institution_id, academic_year_id=year.id if year else None,
                      recorded_by_id=principal.id, **data)
    db.add(a)
    db.flush()
    audit.record(db, principal, "academic.achievement_add", "achievement", a.id, student_id=student.id,
                 institution_id=institution_id, details={"title": a.title})
    return a


def academic_record(db: Session, student_id: uuid.UUID, institutions: set[uuid.UUID] | None) -> dict[str, Any]:
    def scoped(model):
        q = select(model).where(model.student_id == student_id)
        if institutions is not None:
            q = q.where(model.institution_id.in_(institutions))
        return q

    years = {y.id: y for y in db.scalars(select(m.AcademicYear))}
    insts = {i.id: i.name for i in db.scalars(select(m.Institution))}
    assessments = db.scalars(scoped(m.AssessmentRecord).order_by(m.AssessmentRecord.assessed_on.desc())).all()
    exams = db.scalars(scoped(m.ExaminationResult).order_by(m.ExaminationResult.awarded_on.desc())).all()
    reports = db.scalars(scoped(m.AcademicReport).order_by(m.AcademicReport.created_at.desc())).all()
    achievements = db.scalars(scoped(m.Achievement).order_by(m.Achievement.awarded_on.desc())).all()
    subjects = db.execute(
        select(m.StudentSubject).where(m.StudentSubject.student_id == student_id)
    ).scalars().all()
    return {
        "subjects": [
            {"id": str(s.id), "subject": s.subject.name, "academic_year": years[s.academic_year_id].label,
             "teaching_group": s.teaching_group, "level": s.level}
            for s in subjects if institutions is None or s.subject.institution_id in institutions
        ],
        "assessments": [
            {"id": str(a.id), "academic_year": years[a.academic_year_id].label, "school": insts[a.institution_id],
             "institution_id": str(a.institution_id), "subject": a.subject.name, "subject_area": a.subject.area,
             "assessment_type": a.assessment_type, "title": a.title, "assessed_on": a.assessed_on.isoformat(),
             "score": float(a.score) if a.score is not None else None,
             "max_score": float(a.max_score) if a.max_score is not None else None, "grade": a.grade,
             "attainment": a.attainment, "comment": a.comment}
            for a in assessments
        ],
        "examinations": [
            {"id": str(e.id), "academic_year": years[e.academic_year_id].label, "school": insts[e.institution_id],
             "qualification": e.qualification, "awarding_body": e.awarding_body, "series": e.series,
             "subject": e.subject_title, "grade": e.grade, "points": float(e.points) if e.points is not None else None,
             "awarded_on": e.awarded_on.isoformat() if e.awarded_on else None, "source": e.source,
             "verified": e.verified, "certificate_number": e.certificate_number}
            for e in exams
        ],
        "reports": [
            {"id": str(r.id), "academic_year": years[r.academic_year_id].label, "school": insts[r.institution_id],
             "institution_id": str(r.institution_id), "report_type": r.report_type, "title": r.title,
             "status": r.status, "class_teacher_comment": r.class_teacher_comment,
             "headteacher_comment": r.headteacher_comment, "subject_comments": r.subject_comments,
             "attendance_summary": r.attendance_summary,
             "published_at": r.published_at.isoformat() if r.published_at else None}
            for r in reports
        ],
        "achievements": [
            {"id": str(a.id), "category": a.category, "title": a.title, "issuer": a.issuer,
             "awarded_on": a.awarded_on.isoformat(), "description": a.description, "school": insts[a.institution_id]}
            for a in achievements
        ],
    }


def transcript_data(db: Session, student: m.Student, journey: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    return {
        "student": {"child_id": student.child_id,
                    "name": " ".join(x for x in [student.legal_first_name, student.middle_names, student.legal_surname] if x),
                    "date_of_birth": student.date_of_birth.isoformat()},
        "demo": student.is_demo,
        "timeline": journey["timeline"],
        "examinations": record["examinations"],
        "assessments": [
            {"academic_year": a["academic_year"], "subject": a["subject"], "title": a["title"], "date": a["assessed_on"],
             "result": a["grade"] or a["attainment"] or (f"{a['score']}/{a['max_score']}" if a["score"] is not None else None)}
            for a in record["assessments"] if a["assessment_type"] in {"SUMMATIVE", "MOCK_EXAM", "BASELINE"}
        ],
        "achievements": [
            {"date": a["awarded_on"], "category": a["category"], "title": a["title"], "issuer": a["issuer"]}
            for a in record["achievements"]
        ],
    }

"""Construction of a child's chronological educational journey.

The timeline is derived — never stored — from enrolments, class memberships,
transfers, leaving records and academic records, so it always reflects the
underlying data. Rows are per academic-year placement; where a child changed class
mid-year, each placement appears with its own dates.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import attendance as att


def build_journey(db: Session, student: m.Student, detail_institutions: set[uuid.UUID] | None) -> dict[str, Any]:
    """`detail_institutions` limits which schools' detailed records (teacher, attendance, results) are shown.

    None = unrestricted. School names, years, year groups and classes are always shown to
    users entitled to open the child's record, because they form the continuous identity record.
    """
    memberships = db.scalars(
        select(m.ClassMembership).where(m.ClassMembership.student_id == student.id)
        .order_by(m.ClassMembership.start_date, m.ClassMembership.created_at)
    ).all()
    enrolments = {e.id: e for e in db.scalars(select(m.Enrolment).where(m.Enrolment.student_id == student.id))}
    institutions = {i.id: i for i in db.scalars(select(m.Institution))}
    class_ids = [x.class_id for x in memberships if x.class_id]
    teachers: dict[uuid.UUID, list[str]] = defaultdict(list)
    for ta in db.scalars(select(m.TeacherAssignment).where(
        m.TeacherAssignment.class_id.in_(class_ids), m.TeacherAssignment.role == "CLASS_TEACHER"
    )):
        teachers[ta.class_id].append(ta.user.full_name)

    def can_detail(inst_id: uuid.UUID) -> bool:
        return detail_institutions is None or inst_id in detail_institutions

    att_by_year = att.summary_by(
        db, m.AttendanceRecord.academic_year_id, m.AttendanceRecord.student_id == student.id
    )
    results_by_year = dict(db.execute(
        select(m.AssessmentRecord.academic_year_id, func.count())
        .where(m.AssessmentRecord.student_id == student.id).group_by(m.AssessmentRecord.academic_year_id)
    ).all())
    exams_by_year: dict[uuid.UUID, list[dict]] = defaultdict(list)
    for e in db.scalars(select(m.ExaminationResult).where(m.ExaminationResult.student_id == student.id)):
        exams_by_year[e.academic_year_id].append(
            {"qualification": e.qualification, "subject": e.subject_title, "grade": e.grade, "series": e.series}
        )
    reports_by_year: dict[uuid.UUID, list[dict]] = defaultdict(list)
    for r in db.scalars(select(m.AcademicReport).where(
        m.AcademicReport.student_id == student.id, m.AcademicReport.status == "PUBLISHED"
    )):
        reports_by_year[r.academic_year_id].append({"id": str(r.id), "title": r.title, "type": r.report_type})
    achievements_by_year: dict[uuid.UUID, list[str]] = defaultdict(list)
    for a in db.scalars(select(m.Achievement).where(m.Achievement.student_id == student.id)):
        if a.academic_year_id:
            achievements_by_year[a.academic_year_id].append(a.title)

    entries: list[dict[str, Any]] = []
    for mem in memberships:
        inst = institutions[mem.institution_id]
        enrolment = enrolments[mem.enrolment_id]
        detail = can_detail(inst.id)
        year_id = mem.academic_year_id
        if mem.status == "ACTIVE":
            status = "Active" if enrolment.enrolment_type == "MAIN" else "Temporary placement"
        else:
            status = {
                "PROGRESSION": "Completed", "REPEAT": "Completed (repeating year)",
                "CLASS_CHANGE": "Moved class", "YEAR_GROUP_CHANGE": "Moved year group",
                "TRANSFERRED_OUT": "Transferred", "LEFT": "Left", "WITHDRAWN": "Withdrawn",
                "COMPLETED": "Completed phase", "MERGED": "Merged",
            }.get(mem.end_reason or "", "Ended")
        entry = {
            "membership_id": str(mem.id),
            "academic_year_id": str(year_id),
            "academic_year": mem.academic_year.label,
            "institution_id": str(inst.id),
            "school": inst.name,
            "school_type": inst.institution_type,
            "year_group": mem.year_group.name,
            "year_group_code": mem.year_group.code,
            "class_name": mem.school_class.name if mem.school_class else None,
            "start_date": mem.start_date.isoformat(),
            "end_date": mem.end_date.isoformat() if mem.end_date else None,
            "status": status,
            "placement_reason": mem.placement_reason,
            "enrolment_type": enrolment.enrolment_type,
            "admission_number": enrolment.admission_number,
            "details_restricted": not detail,
        }
        if detail:
            s = att_by_year.get(year_id)
            entry.update({
                "class_teacher": ", ".join(teachers.get(mem.class_id, [])) or None,
                "attendance_pct": s["attendance_pct"] if s else None,
                "attendance_sessions": s["possible_sessions"] if s else 0,
                "assessment_count": results_by_year.get(year_id, 0),
                "examinations": exams_by_year.get(year_id, []),
                "reports": reports_by_year.get(year_id, []),
                "achievements": achievements_by_year.get(year_id, []),
            })
        entries.append(entry)

    events: list[dict[str, Any]] = []
    for t in db.scalars(select(m.SchoolTransfer).where(
        m.SchoolTransfer.student_id == student.id, m.SchoolTransfer.status == "COMPLETED"
    )):
        src = institutions.get(t.from_institution_id).name if t.from_institution_id else t.external_institution_name
        dst = institutions.get(t.to_institution_id).name if t.to_institution_id else t.external_institution_name
        events.append({"date": t.effective_date.isoformat(), "type": "TRANSFER",
                       "description": f"Transferred from {src} to {dst}", "reference": t.transfer_number})
    for lr in db.scalars(select(m.LeavingRecord).where(m.LeavingRecord.student_id == student.id)):
        events.append({
            "date": lr.leaving_date.isoformat(), "type": "LEAVING",
            "description": f"Left {institutions[lr.institution_id].name} ({lr.leaving_reason.replace('_', ' ').lower()})"
            + (f" — destination: {lr.destination_name}" if lr.destination_name else ""),
        })
    for e in enrolments.values():
        events.append({
            "date": e.start_date.isoformat(), "type": "ENROLMENT",
            "description": f"Enrolled at {institutions[e.institution_id].name} ({e.entry_route.replace('_', ' ').lower()})",
            "reference": e.admission_number,
        })
    events.sort(key=lambda e: e["date"])

    schools = []
    seen = set()
    for e in sorted(enrolments.values(), key=lambda e: e.start_date):
        if e.institution_id not in seen:
            seen.add(e.institution_id)
        schools.append({
            "institution_id": str(e.institution_id), "school": institutions[e.institution_id].name,
            "start_date": e.start_date.isoformat(), "end_date": e.end_date.isoformat() if e.end_date else None,
            "status": e.status, "enrolment_type": e.enrolment_type,
        })

    return {
        "child_id": student.child_id,
        "student_id": str(student.id),
        "original_registration_date": student.original_registration_date.isoformat(),
        "timeline": entries,
        "events": events,
        "schools": schools,
        "years_recorded": len({e["academic_year"] + e["school"] for e in entries}),
    }


def journey_summary_text(journey: dict[str, Any], name: str) -> str:
    """Plain-language summary used by the assistant (deterministic, no external service)."""
    tl = journey["timeline"]
    if not tl:
        return f"{name} ({journey['child_id']}) has no recorded placements yet."
    first, last = tl[0], tl[-1]
    schools = []
    for e in tl:
        if not schools or schools[-1] != e["school"]:
            schools.append(e["school"])
    parts = [
        f"{name} (Child ID {journey['child_id']}) was first registered on {journey['original_registration_date']}.",
        f"The record covers {len(tl)} placement(s) from {first['academic_year']} ({first['year_group']}, "
        f"{first['school']}) to {last['academic_year']} ({last['year_group']}, {last['school']}).",
    ]
    if len(schools) > 1:
        parts.append("Schools attended in order: " + " → ".join(schools) + ".")
    repeats = [e for e in tl if e["placement_reason"] == "REPEAT"]
    if repeats:
        parts.append(f"The child repeated a year in {repeats[0]['academic_year']}.")
    pcts = [e["attendance_pct"] for e in tl if e.get("attendance_pct") is not None]
    if pcts:
        parts.append(f"Recorded attendance ranged from {min(pcts)}% to {max(pcts)}% across years with data.")
    transfers = [ev for ev in journey["events"] if ev["type"] == "TRANSFER"]
    for t in transfers:
        parts.append(f"{t['description']} on {t['date']}.")
    parts.append(f"Current status: {last['status']}. The Child ID has remained {journey['child_id']} throughout.")
    return " ".join(parts)

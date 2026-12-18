"""Attendance recording and statistics.

Percentage = sessions counted as present / possible sessions, where each code
declares whether it counts as present and whether it counts as a possible session
(e.g. 'not required to attend' is excluded from both). Codes are configurable.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app import models as m
from app.security.access import ensure_can_record
from app.services import audit
from app.services.common import academic_year_for_date, bad_request, conflict

# Default, configurable code set modelled on common English school register practice.
DEFAULT_CODES = [
    ("/", "Present", "PRESENT", True, True),
    ("L", "Late (before registers closed)", "LATE", True, True),
    ("U", "Late (after registers closed)", "UNAUTHORISED_ABSENCE", False, True),
    ("ED", "Early departure (authorised)", "PRESENT", True, True),
    ("B", "Educated off site (approved educational activity)", "APPROVED_EDUCATIONAL", True, True),
    ("V", "Educational visit or trip", "APPROVED_EDUCATIONAL", True, True),
    ("P", "Approved sporting activity", "APPROVED_EDUCATIONAL", True, True),
    ("RL", "Remote learning (approved)", "REMOTE", True, True),
    ("M", "Medical or dental appointment", "AUTHORISED_ABSENCE", False, True),
    ("I", "Illness", "AUTHORISED_ABSENCE", False, True),
    ("C", "Authorised absence — other exceptional circumstances", "AUTHORISED_ABSENCE", False, True),
    ("R", "Religious observance", "AUTHORISED_ABSENCE", False, True),
    ("E", "Suspended or excluded", "AUTHORISED_ABSENCE", False, True),
    ("G", "Unauthorised holiday", "UNAUTHORISED_ABSENCE", False, True),
    ("O", "Unauthorised absence — other", "UNAUTHORISED_ABSENCE", False, True),
    ("N", "Reason not yet provided", "UNAUTHORISED_ABSENCE", False, True),
    ("X", "Not required to attend", "NOT_REQUIRED", False, False),
    ("#", "Planned whole-school closure", "NOT_REQUIRED", False, False),
]


def codes_for(db: Session, institution_id: uuid.UUID | None) -> list[m.AttendanceCode]:
    rows = db.scalars(
        select(m.AttendanceCode)
        .where(m.AttendanceCode.is_active.is_(True))
        .where((m.AttendanceCode.institution_id.is_(None)) | (m.AttendanceCode.institution_id == institution_id))
        .order_by(m.AttendanceCode.sort_order)
    ).all()
    # Institution-specific codes override global ones with the same symbol.
    by_code: dict[str, m.AttendanceCode] = {}
    for r in rows:
        if r.code not in by_code or r.institution_id is not None:
            by_code[r.code] = r
    return sorted(by_code.values(), key=lambda c: c.sort_order)


def class_register(db: Session, school_class: m.SchoolClass, on: date, session: str) -> dict[str, Any]:
    members = db.execute(
        select(m.ClassMembership, m.Student)
        .join(m.Student, m.Student.id == m.ClassMembership.student_id)
        .where(
            m.ClassMembership.class_id == school_class.id,
            m.ClassMembership.start_date <= on,
            (m.ClassMembership.end_date.is_(None)) | (m.ClassMembership.end_date >= on),
        )
        .order_by(m.Student.legal_surname, m.Student.legal_first_name)
    ).all()
    marks = {
        r.enrolment_id: r
        for r in db.scalars(
            select(m.AttendanceRecord).where(
                m.AttendanceRecord.class_id == school_class.id, m.AttendanceRecord.date == on,
                m.AttendanceRecord.session == session,
            )
        )
    }
    rows = []
    for mem, s in members:
        mark = marks.get(mem.enrolment_id)
        rows.append({
            "student_id": str(s.id), "child_id": s.child_id,
            "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}",
            "enrolment_id": str(mem.enrolment_id),
            "code": mark.code.code if mark else None, "minutes_late": mark.minutes_late if mark else None,
            "note": mark.note if mark else None, "departure_time": mark.departure_time if mark else None,
        })
    return {
        "class_id": str(school_class.id), "class_name": school_class.name,
        "year_group": school_class.year_group.name, "date": on.isoformat(), "session": session,
        "complete": bool(rows) and all(r["code"] for r in rows), "rows": rows,
    }


def record_marks(db: Session, principal, school_class: m.SchoolClass, on: date, session: str,
                 marks: list[dict[str, Any]]) -> int:
    if session not in {"AM", "PM"}:
        raise bad_request("Session must be AM or PM")
    if on > date.today():
        raise bad_request("Attendance cannot be recorded for a future date")
    year = academic_year_for_date(db, school_class.institution_id, on)
    if year is None or year.id != school_class.academic_year_id:
        raise bad_request("Date is outside this class's academic year")
    term_id = db.scalar(
        select(m.Term.id).where(
            m.Term.academic_year_id == year.id, m.Term.term_type == "TERM", m.Term.start_date <= on, m.Term.end_date >= on
        )
    )
    codes = {c.code: c for c in codes_for(db, school_class.institution_id)}
    saved = 0
    for mark in marks:
        code = codes.get(mark["code"])
        if code is None:
            raise bad_request(f"Unknown attendance code '{mark['code']}'")
        enrolment = db.get(m.Enrolment, uuid.UUID(str(mark["enrolment_id"])))
        if enrolment is None or enrolment.institution_id != school_class.institution_id:
            raise bad_request("Enrolment does not belong to this school")
        member = db.scalar(
            select(m.ClassMembership.id).where(
                m.ClassMembership.enrolment_id == enrolment.id, m.ClassMembership.class_id == school_class.id,
                m.ClassMembership.start_date <= on,
                (m.ClassMembership.end_date.is_(None)) | (m.ClassMembership.end_date >= on),
            )
        )
        if member is None:
            raise bad_request("Pupil is not in this class on that date")
        ensure_can_record(db, principal, "attendance.record", enrolment.student_id, school_class.institution_id)
        existing = db.scalar(
            select(m.AttendanceRecord).where(
                m.AttendanceRecord.enrolment_id == enrolment.id, m.AttendanceRecord.date == on,
                m.AttendanceRecord.session == session,
            )
        )
        if existing and existing.code_id != code.id and on < date.today() - timedelta(days=7):
            # Historic amendments need the broader amend permission.
            principal.require("attendance.amend", school_class.institution_id)
        if existing:
            if existing.code_id != code.id or existing.minutes_late != mark.get("minutes_late"):
                audit.record(db, principal, "attendance.amend", "attendance_record", existing.id,
                             student_id=enrolment.student_id, institution_id=school_class.institution_id,
                             details={"date": on.isoformat(), "session": session, "from": existing.code.code,
                                      "to": code.code})
            existing.code_id = code.id
            existing.minutes_late = mark.get("minutes_late")
            existing.note = mark.get("note")
            existing.departure_time = mark.get("departure_time")
            existing.recorded_by_id = principal.id
        else:
            db.add(m.AttendanceRecord(
                student_id=enrolment.student_id, enrolment_id=enrolment.id, institution_id=school_class.institution_id,
                academic_year_id=year.id, class_id=school_class.id, term_id=term_id, date=on, session=session,
                code_id=code.id, minutes_late=mark.get("minutes_late"), note=mark.get("note"),
                departure_time=mark.get("departure_time"), recorded_by_id=principal.id,
            ))
        saved += 1
    db.flush()
    audit.record(db, principal, "attendance.register_saved", "class", school_class.id,
                 institution_id=school_class.institution_id,
                 details={"date": on.isoformat(), "session": session, "marks": saved})
    return saved


def _summary_columns():
    c = m.AttendanceCode
    return (
        func.count().filter(c.counts_as_possible.is_(True)).label("possible"),
        func.count().filter(and_(c.counts_as_possible.is_(True), c.counts_as_present.is_(True))).label("present"),
        func.count().filter(c.category == "AUTHORISED_ABSENCE").label("authorised"),
        func.count().filter(c.category == "UNAUTHORISED_ABSENCE").label("unauthorised"),
        func.count().filter(c.category == "LATE").label("late"),
        func.count().filter(c.category == "APPROVED_EDUCATIONAL").label("approved_educational"),
        func.count().filter(c.category == "REMOTE").label("remote"),
        func.count().filter(c.code == "ED").label("early_departure"),
        func.count().filter(c.code == "M").label("medical"),
    )


def _to_summary(row) -> dict[str, Any]:
    possible = row.possible or 0
    present = row.present or 0
    return {
        "possible_sessions": possible, "present_sessions": present,
        "attendance_pct": round(100.0 * present / possible, 1) if possible else None,
        "authorised_absences": row.authorised or 0, "unauthorised_absences": row.unauthorised or 0,
        "late": row.late or 0, "approved_educational": row.approved_educational or 0, "remote": row.remote or 0,
        "early_departures": row.early_departure or 0, "medical": row.medical or 0,
    }


def summary(db: Session, *filters) -> dict[str, Any]:
    q = select(*_summary_columns()).select_from(m.AttendanceRecord).join(m.AttendanceCode).where(*filters)
    return _to_summary(db.execute(q).one())


def summary_by(db: Session, group_col, *filters) -> dict[Any, dict[str, Any]]:
    q = (
        select(group_col, *_summary_columns()).select_from(m.AttendanceRecord).join(m.AttendanceCode)
        .where(*filters).group_by(group_col)
    )
    return {row[0]: _to_summary(row) for row in db.execute(q)}


def student_history(db: Session, student_id: uuid.UUID, institutions: set[uuid.UUID] | None,
                    academic_year_id: uuid.UUID | None = None, limit: int = 400) -> dict[str, Any]:
    filters = [m.AttendanceRecord.student_id == student_id]
    if institutions is not None:
        filters.append(m.AttendanceRecord.institution_id.in_(institutions))
    if academic_year_id:
        filters.append(m.AttendanceRecord.academic_year_id == academic_year_id)
    by_year = summary_by(db, m.AttendanceRecord.academic_year_id, *filters)
    years = {y.id: y for y in db.scalars(select(m.AcademicYear).where(m.AcademicYear.id.in_(list(by_year))))}
    insts = {i.id: i.name for i in db.scalars(select(m.Institution))}
    recent = db.execute(
        select(m.AttendanceRecord, m.AttendanceCode)
        .join(m.AttendanceCode).where(*filters)
        .order_by(m.AttendanceRecord.date.desc(), m.AttendanceRecord.session.desc()).limit(limit)
    ).all()
    return {
        "overall": summary(db, *filters),
        "by_year": [
            {"academic_year_id": str(yid), "label": years[yid].label, "institution": insts.get(years[yid].institution_id),
             **s}
            for yid, s in sorted(by_year.items(), key=lambda kv: years[kv[0]].start_date)
        ],
        "recent": [
            {"date": r.date.isoformat(), "session": r.session, "code": c.code, "label": c.label,
             "category": c.category, "minutes_late": r.minutes_late, "note": r.note}
            for r, c in recent
        ],
    }


def weekly_trend(db: Session, *filters, weeks: int = 16) -> list[dict[str, Any]]:
    week = func.date_trunc("week", m.AttendanceRecord.date).label("week")
    q = (
        select(week, *_summary_columns()).select_from(m.AttendanceRecord).join(m.AttendanceCode)
        .where(*filters).group_by(week).order_by(week.desc()).limit(weeks)
    )
    return [{"week": row.week.date().isoformat(), **_to_summary(row)} for row in reversed(db.execute(q).all())]


def pattern_flags(db: Session, institution_ids: set[uuid.UUID] | None, academic_year_ids: list[uuid.UUID],
                  threshold_pct: float = 90.0) -> list[dict[str, Any]]:
    """Data patterns for human review (low attendance, repeated Monday/Friday absences, recent drop).

    These are administrative data observations, not judgements about a child or family.
    """
    filters = [m.AttendanceRecord.academic_year_id.in_(academic_year_ids)]
    if institution_ids is not None:
        filters.append(m.AttendanceRecord.institution_id.in_(institution_ids))
    per_student = summary_by(db, m.AttendanceRecord.student_id, *filters)
    dow = func.extract("isodow", m.AttendanceRecord.date)
    edge_absence = dict(db.execute(
        select(m.AttendanceRecord.student_id, func.count())
        .join(m.AttendanceCode)
        .where(*filters, m.AttendanceCode.counts_as_present.is_(False), m.AttendanceCode.counts_as_possible.is_(True),
               dow.in_([1, 5]))
        .group_by(m.AttendanceRecord.student_id)
    ).all())
    all_absence = dict(db.execute(
        select(m.AttendanceRecord.student_id, func.count())
        .join(m.AttendanceCode)
        .where(*filters, m.AttendanceCode.counts_as_present.is_(False), m.AttendanceCode.counts_as_possible.is_(True))
        .group_by(m.AttendanceRecord.student_id)
    ).all())
    recent_cut = date.today() - timedelta(days=28)
    recent = summary_by(db, m.AttendanceRecord.student_id, *filters, m.AttendanceRecord.date >= recent_cut)
    flags = []
    students = {s.id: s for s in db.scalars(select(m.Student).where(m.Student.id.in_(list(per_student))))}
    for sid, s in per_student.items():
        notes = []
        pct = s["attendance_pct"]
        if pct is not None and s["possible_sessions"] >= 20 and pct < threshold_pct:
            notes.append(f"Attendance {pct}% is below the {threshold_pct:.0f}% review threshold")
        total_abs, edge = all_absence.get(sid, 0), edge_absence.get(sid, 0)
        if total_abs >= 6 and edge / total_abs >= 0.7:
            notes.append(f"{edge} of {total_abs} absence sessions fall on Mondays or Fridays")
        r = recent.get(sid)
        if r and pct and r["attendance_pct"] is not None and r["possible_sessions"] >= 10 and pct - r["attendance_pct"] >= 10:
            notes.append(f"Last 4 weeks {r['attendance_pct']}% vs {pct}% for the year")
        if notes and sid in students:
            st = students[sid]
            flags.append({
                "student_id": str(sid), "child_id": st.child_id,
                "name": f"{st.preferred_name or st.legal_first_name} {st.legal_surname}",
                "attendance_pct": pct, "observations": notes,
            })
    flags.sort(key=lambda f: f["attendance_pct"] if f["attendance_pct"] is not None else 100)
    return flags


def ensure_codes(db: Session) -> None:
    if db.scalar(select(func.count()).select_from(m.AttendanceCode)):
        return
    for i, (code, label, cat, present, possible) in enumerate(DEFAULT_CODES):
        db.add(m.AttendanceCode(code=code, label=label, category=cat, counts_as_present=present,
                                counts_as_possible=possible, sort_order=i))
    db.flush()


def create_code(db: Session, principal, institution_id: uuid.UUID | None, data: dict[str, Any]) -> m.AttendanceCode:
    exists = db.scalar(select(m.AttendanceCode.id).where(
        m.AttendanceCode.code == data["code"],
        (m.AttendanceCode.institution_id == institution_id) if institution_id else m.AttendanceCode.institution_id.is_(None),
    ))
    if exists:
        raise conflict("Code already exists in this scope")
    code = m.AttendanceCode(institution_id=institution_id, **data)
    db.add(code)
    db.flush()
    audit.record(db, principal, "attendance.code_create", "attendance_code", code.id, institution_id=institution_id,
                 details=data)
    return code


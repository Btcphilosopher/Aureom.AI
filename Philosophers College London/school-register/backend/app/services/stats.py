"""Aggregate statistics for dashboards and the reporting engine.

All outputs are counts and rates — no names or identifiers. When `anonymise` is set,
cells below the configured small-cell threshold are suppressed (returned as None with
`suppressed: true`) to reduce re-identification risk in shared statistical reports.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import Session

from app import models as m
from app.core.config import get_settings
from app.services import attendance as att


def _scope(col, scope: set[uuid.UUID] | None):
    return True if scope is None else col.in_(scope or {uuid.uuid4()})


def suppress(value: int | None, anonymise: bool) -> int | None:
    if not anonymise or value is None:
        return value
    return None if 0 < value < get_settings().small_cell_threshold else value


def current_year_ids(db: Session, scope: set[uuid.UUID] | None) -> list[uuid.UUID]:
    return list(db.scalars(select(m.AcademicYear.id).where(
        m.AcademicYear.status == "CURRENT", _scope(m.AcademicYear.institution_id, scope))))


def dashboard(db: Session, scope: set[uuid.UUID] | None) -> dict[str, Any]:
    today = date.today()
    active = db.scalar(select(func.count(func.distinct(m.Enrolment.student_id))).where(
        m.Enrolment.status == "ACTIVE", _scope(m.Enrolment.institution_id, scope)))
    new_adm = db.scalar(select(func.count()).select_from(m.Enrolment).where(
        m.Enrolment.start_date >= today - timedelta(days=30), _scope(m.Enrolment.institution_id, scope)))
    by_yg = db.execute(
        select(m.YearGroup.name, m.YearGroup.ordinal, func.count())
        .select_from(m.ClassMembership).join(m.YearGroup, m.YearGroup.id == m.ClassMembership.year_group_id)
        .join(m.Enrolment, m.Enrolment.id == m.ClassMembership.enrolment_id)
        .where(m.ClassMembership.status == "ACTIVE", m.Enrolment.status == "ACTIVE",
               _scope(m.ClassMembership.institution_id, scope))
        .group_by(m.YearGroup.name, m.YearGroup.ordinal).order_by(m.YearGroup.ordinal)
    ).all()
    merged: dict[str, int] = {}
    order: dict[str, int] = {}
    for name, ordinal, count in by_yg:
        merged[name] = merged.get(name, 0) + count
        order[name] = ordinal
    year_ids = current_year_ids(db, scope)
    att_filters = [m.AttendanceRecord.academic_year_id.in_(year_ids), _scope(m.AttendanceRecord.institution_id, scope)]
    att_today = att.summary(db, m.AttendanceRecord.date == today, _scope(m.AttendanceRecord.institution_id, scope))
    last_school_day = db.scalar(select(func.max(m.AttendanceRecord.date)).where(
        _scope(m.AttendanceRecord.institution_id, scope)))
    att_last = att.summary(db, m.AttendanceRecord.date == last_school_day,
                           _scope(m.AttendanceRecord.institution_id, scope)) if last_school_day else None
    pending_transfers = db.scalar(select(func.count()).select_from(m.SchoolTransfer).where(
        m.SchoolTransfer.status.in_(["REQUESTED", "UNDER_REVIEW", "APPROVED"]),
        or_(_scope(m.SchoolTransfer.from_institution_id, scope), _scope(m.SchoolTransfer.to_institution_id, scope))))
    pending_admissions = db.scalar(select(func.count()).select_from(m.Admission).where(
        m.Admission.status.in_(["SUBMITTED", "DUPLICATE_REVIEW", "VALIDATED"]), _scope(m.Admission.institution_id, scope)))
    runs = db.execute(
        select(m.ProgressionRun, m.AcademicYear.label).join(
            m.AcademicYear, m.AcademicYear.id == m.ProgressionRun.from_academic_year_id)
        .where(m.ProgressionRun.status.in_(["DRAFT", "APPROVED"]), _scope(m.ProgressionRun.institution_id, scope))
    ).all()
    upcoming_years = db.execute(
        select(m.AcademicYear.label, m.AcademicYear.end_date, m.Institution.name)
        .join(m.Institution, m.Institution.id == m.AcademicYear.institution_id)
        .where(m.AcademicYear.status == "CURRENT", _scope(m.AcademicYear.institution_id, scope))
    ).all()
    open_recon = db.scalar(select(func.count()).select_from(m.IdentityReconciliation).where(
        m.IdentityReconciliation.status == "OPEN"))
    return {
        "total_active_pupils": active or 0,
        "new_admissions_30d": new_adm or 0,
        "pupils_by_year_group": [{"year_group": k, "count": v} for k, v in sorted(merged.items(), key=lambda kv: order[kv[0]])],
        "attendance_today": att_today,
        "attendance_last_recorded_day": {"date": last_school_day.isoformat() if last_school_day else None,
                                         **(att_last or {})},
        "attendance_year_to_date": att.summary(db, *att_filters),
        "attendance_trend": att.weekly_trend(db, *att_filters, weeks=12),
        "pending_transfers": pending_transfers or 0,
        "pending_admissions": pending_admissions or 0,
        "open_identity_reconciliations": open_recon or 0,
        "upcoming_progression": [
            {"school": n, "academic_year": label, "ends": end.isoformat(), "days_remaining": (end - today).days}
            for label, end, n in upcoming_years
        ],
        "progression_runs_open": [{"id": str(r.id), "from_year": label, "status": r.status} for r, label in runs],
        "incomplete_records": len(incomplete_records(db, scope, limit=500)),
    }


def incomplete_records(db: Session, scope: set[uuid.UUID] | None, limit: int = 200) -> list[dict[str, Any]]:
    """Active pupils missing administrative essentials."""
    students = db.scalars(select(m.Student).where(
        m.Student.status == "ACTIVE",
        m.Student.id.in_(select(m.Enrolment.student_id).where(
            m.Enrolment.status == "ACTIVE", _scope(m.Enrolment.institution_id, scope))),
    )).all()
    ids = [s.id for s in students]
    guardian_counts = dict(db.execute(
        select(m.StudentGuardianRelationship.student_id, func.count())
        .where(m.StudentGuardianRelationship.student_id.in_(ids), m.StudentGuardianRelationship.valid_to.is_(None))
        .group_by(m.StudentGuardianRelationship.student_id)).all())
    emergency = dict(db.execute(
        select(m.StudentGuardianRelationship.student_id, func.count())
        .where(m.StudentGuardianRelationship.student_id.in_(ids), m.StudentGuardianRelationship.valid_to.is_(None),
               m.StudentGuardianRelationship.is_emergency_contact.is_(True))
        .group_by(m.StudentGuardianRelationship.student_id)).all())
    no_class = set(db.scalars(select(m.ClassMembership.student_id).where(
        m.ClassMembership.student_id.in_(ids), m.ClassMembership.status == "ACTIVE", m.ClassMembership.class_id.is_(None))))
    consent = set(db.scalars(select(m.ConsentRecord.student_id).where(
        m.ConsentRecord.student_id.in_(ids), m.ConsentRecord.consent_type == "PHOTOGRAPH_ADMIN")))
    out = []
    for s in students:
        missing = []
        if not s.address_line1 or not s.postcode:
            missing.append("Home address")
        if not s.preferred_language:
            missing.append("Preferred language")
        if not guardian_counts.get(s.id):
            missing.append("Parent/guardian contact")
        elif not emergency.get(s.id):
            missing.append("Emergency contact")
        if s.id in no_class:
            missing.append("Class allocation")
        if s.id not in consent:
            missing.append("Photograph consent decision")
        if missing:
            out.append({"student_id": str(s.id), "child_id": s.child_id,
                        "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}", "missing": missing})
        if len(out) >= limit:
            break
    return out


def population_report(db: Session, scope: set[uuid.UUID] | None, institution_id: uuid.UUID | None = None,
                      anonymise: bool = False) -> dict[str, Any]:
    sc = {institution_id} if institution_id else scope
    years = db.scalars(select(m.AcademicYear).where(_scope(m.AcademicYear.institution_id, sc))
                       .order_by(m.AcademicYear.start_date)).all()
    labels = sorted({y.label for y in years})
    by_label: dict[str, list[uuid.UUID]] = {}
    for y in years:
        by_label.setdefault(y.label, []).append(y.id)
    rows = []
    for label in labels:
        ids = by_label[label]
        yrs = [y for y in years if y.id in ids]
        start, end = min(y.start_date for y in yrs), max(y.end_date for y in yrs)
        on_roll = db.scalar(select(func.count(func.distinct(m.ClassMembership.student_id))).where(
            m.ClassMembership.academic_year_id.in_(ids)))
        admissions = db.scalar(select(func.count()).select_from(m.Enrolment).where(
            _scope(m.Enrolment.institution_id, sc), m.Enrolment.start_date.between(start, end),
            m.Enrolment.entry_route.in_(["ADMISSION", "READMISSION"])))
        transfers_in = db.scalar(select(func.count()).select_from(m.Enrolment).where(
            _scope(m.Enrolment.institution_id, sc), m.Enrolment.start_date.between(start, end),
            m.Enrolment.entry_route == "TRANSFER_IN"))
        departures = db.scalar(select(func.count()).select_from(m.LeavingRecord).where(
            _scope(m.LeavingRecord.institution_id, sc), m.LeavingRecord.leaving_date.between(start, end)))
        transfers_out = db.scalar(select(func.count()).select_from(m.LeavingRecord).where(
            _scope(m.LeavingRecord.institution_id, sc), m.LeavingRecord.leaving_date.between(start, end),
            m.LeavingRecord.leaving_reason.in_(["TRANSFERRED", "MOVED_ABROAD"])))
        a = att.summary(db, m.AttendanceRecord.academic_year_id.in_(ids))
        rows.append({
            "academic_year": label, "pupils_on_roll": suppress(on_roll, anonymise),
            "admissions": suppress(admissions, anonymise), "transfers_in": suppress(transfers_in, anonymise),
            "departures": suppress(departures, anonymise), "transfers_out": suppress(transfers_out, anonymise),
            "attendance_pct": a["attendance_pct"],
        })
    return {"rows": rows, "anonymised": anonymise, "small_cell_threshold": get_settings().small_cell_threshold}


def year_group_breakdown(db: Session, academic_year_ids: list[uuid.UUID], anonymise: bool = False) -> list[dict]:
    rows = db.execute(
        select(m.Institution.name, m.YearGroup.name, m.YearGroup.ordinal, m.SchoolClass.name,
               func.count(func.distinct(m.ClassMembership.student_id)))
        .select_from(m.ClassMembership)
        .join(m.YearGroup, m.YearGroup.id == m.ClassMembership.year_group_id)
        .join(m.Institution, m.Institution.id == m.ClassMembership.institution_id)
        .join(m.SchoolClass, m.SchoolClass.id == m.ClassMembership.class_id, isouter=True)
        .where(m.ClassMembership.academic_year_id.in_(academic_year_ids), m.ClassMembership.status == "ACTIVE")
        .group_by(m.Institution.name, m.YearGroup.name, m.YearGroup.ordinal, m.SchoolClass.name)
        .order_by(m.Institution.name, m.YearGroup.ordinal, m.SchoolClass.name)
    ).all()
    return [{"school": s, "year_group": yg, "class_name": c, "pupils": suppress(n, anonymise)}
            for s, yg, _o, c, n in rows]


def attendance_report(db: Session, academic_year_ids: list[uuid.UUID], term_id: uuid.UUID | None = None,
                      year_group_id: uuid.UUID | None = None, class_id: uuid.UUID | None = None) -> dict[str, Any]:
    f = [m.AttendanceRecord.academic_year_id.in_(academic_year_ids)]
    if term_id:
        f.append(m.AttendanceRecord.term_id == term_id)
    if class_id:
        f.append(m.AttendanceRecord.class_id == class_id)
    if year_group_id:
        f.append(m.AttendanceRecord.class_id.in_(select(m.SchoolClass.id).where(m.SchoolClass.year_group_id == year_group_id)))
    by_class = att.summary_by(db, m.AttendanceRecord.class_id, *f)
    classes = {c.id: c for c in db.scalars(select(m.SchoolClass).where(m.SchoolClass.id.in_(list(by_class))))}
    by_code = db.execute(
        select(m.AttendanceCode.code, m.AttendanceCode.label, func.count())
        .select_from(m.AttendanceRecord).join(m.AttendanceCode).where(*f)
        .group_by(m.AttendanceCode.code, m.AttendanceCode.label).order_by(func.count().desc())
    ).all()
    persistent = 0
    per_student = att.summary_by(db, m.AttendanceRecord.student_id, *f)
    for s in per_student.values():
        if s["attendance_pct"] is not None and s["possible_sessions"] >= 20 and s["attendance_pct"] < 90:
            persistent += 1
    return {
        "overall": att.summary(db, *f),
        "weekly_trend": att.weekly_trend(db, *f, weeks=40),
        "by_class": sorted([
            {"class_id": str(cid), "class_name": classes[cid].name if cid in classes else "—",
             "year_group": classes[cid].year_group.name if cid in classes else "—",
             "ordinal": classes[cid].year_group.ordinal if cid in classes else 99, **s}
            for cid, s in by_class.items()], key=lambda r: (r["ordinal"], r["class_name"])),
        "by_code": [{"code": c, "label": lbl, "sessions": n} for c, lbl, n in by_code],
        "pupils_below_90pct": persistent,
        "pupils_with_data": len(per_student),
    }


def progression_report(db: Session, scope: set[uuid.UUID] | None) -> list[dict[str, Any]]:
    rows = db.execute(
        select(m.AcademicYear.label, m.ClassMembership.placement_reason, func.count())
        .join(m.AcademicYear, m.AcademicYear.id == m.ClassMembership.academic_year_id)
        .where(_scope(m.ClassMembership.institution_id, scope))
        .group_by(m.AcademicYear.label, m.ClassMembership.placement_reason)
    ).all()
    out: dict[str, dict[str, int]] = {}
    for label, reason, n in rows:
        out.setdefault(label, {})[reason] = n
    return [{"academic_year": k, **v} for k, v in sorted(out.items())]


def exam_outcomes(db: Session, scope: set[uuid.UUID] | None, anonymise: bool = False) -> list[dict[str, Any]]:
    rows = db.execute(
        select(m.ExaminationResult.series, m.ExaminationResult.qualification, m.ExaminationResult.grade, func.count())
        .where(_scope(m.ExaminationResult.institution_id, scope))
        .group_by(m.ExaminationResult.series, m.ExaminationResult.qualification, m.ExaminationResult.grade)
        .order_by(m.ExaminationResult.series, m.ExaminationResult.qualification, m.ExaminationResult.grade)
    ).all()
    return [{"series": s, "qualification": q, "grade": g, "entries": suppress(n, anonymise)} for s, q, g, n in rows]


def transfer_report(db: Session, scope: set[uuid.UUID] | None) -> list[dict[str, Any]]:
    year = extract("year", m.SchoolTransfer.effective_date)
    rows = db.execute(
        select(year, m.SchoolTransfer.transfer_type, m.SchoolTransfer.status, func.count())
        .where(or_(_scope(m.SchoolTransfer.from_institution_id, scope), _scope(m.SchoolTransfer.to_institution_id, scope)))
        .group_by(year, m.SchoolTransfer.transfer_type, m.SchoolTransfer.status)
    ).all()
    return [{"year": int(y), "transfer_type": t, "status": s, "count": n} for y, t, s, n in rows]


def alumni_numbers(db: Session, scope: set[uuid.UUID] | None) -> list[dict[str, Any]]:
    rows = db.execute(
        select(m.Institution.name, m.AlumniRecord.leaving_year, func.count())
        .join(m.Institution, m.Institution.id == m.AlumniRecord.institution_id)
        .where(_scope(m.AlumniRecord.institution_id, scope))
        .group_by(m.Institution.name, m.AlumniRecord.leaving_year)
        .order_by(m.AlumniRecord.leaving_year)
    ).all()
    return [{"school": s, "leaving_year": y, "alumni": n} for s, y, n in rows]

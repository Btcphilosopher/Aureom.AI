"""Academic years, terms, year groups, classes and end-of-year progression."""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import audit
from app.services.common import bad_request, conflict

STANDARD_YEAR_GROUPS = [
    ("N", "Nursery", "EARLY_YEARS"), ("R", "Reception", "EARLY_YEARS"),
    *[(f"Y{i}", f"Year {i}", "PRIMARY") for i in range(1, 7)],
    *[(f"Y{i}", f"Year {i}", "SECONDARY") for i in range(7, 12)],
    ("Y12", "Year 12", "SIXTH_FORM"), ("Y13", "Year 13", "SIXTH_FORM"),
]
STANDARD_ORDINALS = {code: i for i, (code, _, _) in enumerate(STANDARD_YEAR_GROUPS)}


def create_year_groups(db: Session, institution: m.Institution, codes: list[str]) -> list[m.YearGroup]:
    out = []
    lookup = {c: (n, p) for c, n, p in STANDARD_YEAR_GROUPS}
    for i, code in enumerate(codes):
        name, phase = lookup[code]
        yg = m.YearGroup(institution_id=institution.id, code=code, name=name, ordinal=STANDARD_ORDINALS[code],
                         phase=phase, is_final=(i == len(codes) - 1))
        db.add(yg)
        out.append(yg)
    db.flush()
    return out


def create_academic_year(db: Session, principal, institution_id: uuid.UUID, label: str, start: date, end: date,
                         terms: list[dict[str, Any]] | None = None, copy_classes_from: uuid.UUID | None = None,
                         make_current: bool = False) -> m.AcademicYear:
    if end <= start:
        raise bad_request("End date must be after start date")
    overlap = db.scalar(select(m.AcademicYear.id).where(
        m.AcademicYear.institution_id == institution_id, m.AcademicYear.start_date <= end, m.AcademicYear.end_date >= start
    ))
    if overlap:
        raise conflict("Dates overlap an existing academic year")
    year = m.AcademicYear(institution_id=institution_id, label=label, start_date=start, end_date=end, status="PLANNING")
    db.add(year)
    db.flush()
    for t in terms or default_terms(start):
        if not (start <= t["start_date"] <= t["end_date"] <= end):
            raise bad_request(f"Term '{t['name']}' falls outside the academic year")
        db.add(m.Term(academic_year_id=year.id, **t))
    if copy_classes_from:
        src = db.get(m.AcademicYear, copy_classes_from)
        if src is None or src.institution_id != institution_id:
            raise bad_request("Source year not found for this school")
        for c in db.scalars(select(m.SchoolClass).where(m.SchoolClass.academic_year_id == src.id)):
            db.add(m.SchoolClass(institution_id=institution_id, academic_year_id=year.id, year_group_id=c.year_group_id,
                                 name=c.name, capacity=c.capacity, room=c.room))
    db.flush()
    if make_current:
        set_current(db, principal, year)
    audit.record(db, principal, "academic_year.create", "academic_year", year.id, institution_id=institution_id,
                 details={"label": label})
    return year


def default_terms(start: date) -> list[dict[str, Any]]:
    y = start.year
    return [
        {"name": "Autumn term", "term_type": "TERM", "start_date": start, "end_date": date(y, 12, 19)},
        {"name": "Christmas holiday", "term_type": "HOLIDAY", "start_date": date(y, 12, 20), "end_date": date(y + 1, 1, 4)},
        {"name": "Spring term", "term_type": "TERM", "start_date": date(y + 1, 1, 5), "end_date": date(y + 1, 3, 27)},
        {"name": "Easter holiday", "term_type": "HOLIDAY", "start_date": date(y + 1, 3, 28), "end_date": date(y + 1, 4, 12)},
        {"name": "Summer term", "term_type": "TERM", "start_date": date(y + 1, 4, 13), "end_date": date(y + 1, 7, 22)},
    ]


def set_current(db: Session, principal, year: m.AcademicYear) -> None:
    for other in db.scalars(select(m.AcademicYear).where(
        m.AcademicYear.institution_id == year.institution_id, m.AcademicYear.status == "CURRENT",
        m.AcademicYear.id != year.id,
    )):
        other.status = "CLOSED" if other.end_date < year.start_date else "PLANNING"
    db.flush()
    year.status = "CURRENT"
    db.flush()
    audit.record(db, principal, "academic_year.set_current", "academic_year", year.id,
                 institution_id=year.institution_id, details={"label": year.label})


def next_year_group(db: Session, yg: m.YearGroup) -> m.YearGroup | None:
    return db.scalar(
        select(m.YearGroup).where(m.YearGroup.institution_id == yg.institution_id, m.YearGroup.ordinal > yg.ordinal)
        .order_by(m.YearGroup.ordinal).limit(1)
    )


def _matching_class(db: Session, to_year: m.AcademicYear, year_group: m.YearGroup,
                    prefer_name: str | None) -> m.SchoolClass | None:
    classes = db.scalars(select(m.SchoolClass).where(
        m.SchoolClass.academic_year_id == to_year.id, m.SchoolClass.year_group_id == year_group.id
    ).order_by(m.SchoolClass.name)).all()
    for c in classes:
        if c.name == prefer_name:
            return c
    return classes[0] if classes else None


def create_progression_run(db: Session, principal, from_year: m.AcademicYear, to_year: m.AcademicYear) -> m.ProgressionRun:
    if from_year.institution_id != to_year.institution_id:
        raise bad_request("Both academic years must belong to the same school")
    if to_year.start_date <= from_year.start_date:
        raise bad_request("Target year must follow the source year")
    open_run = db.scalar(select(m.ProgressionRun).where(
        m.ProgressionRun.from_academic_year_id == from_year.id, m.ProgressionRun.status.in_(["DRAFT", "APPROVED"])
    ))
    if open_run:
        raise conflict("A progression run for this year is already open")
    run = m.ProgressionRun(institution_id=from_year.institution_id, from_academic_year_id=from_year.id,
                           to_academic_year_id=to_year.id, status="DRAFT", created_by_id=principal.id)
    db.add(run)
    db.flush()
    memberships = db.scalars(
        select(m.ClassMembership)
        .join(m.Enrolment, m.Enrolment.id == m.ClassMembership.enrolment_id)
        .where(m.ClassMembership.academic_year_id == from_year.id, m.ClassMembership.status == "ACTIVE",
               m.Enrolment.status == "ACTIVE", m.Enrolment.enrolment_type == "MAIN")
    ).all()
    for mem in memberships:
        nyg = next_year_group(db, mem.year_group)
        if nyg is None or mem.year_group.is_final:
            outcome, target_yg, target_class = "LEAVE", None, None
        else:
            outcome = "PROMOTE"
            target_yg = nyg
            target_class = _matching_class(db, to_year, nyg, mem.school_class.name if mem.school_class else None)
        db.add(m.ProgressionDecision(
            run_id=run.id, student_id=mem.student_id, enrolment_id=mem.enrolment_id, from_membership_id=mem.id,
            outcome=outcome, target_year_group_id=target_yg.id if target_yg else None,
            target_class_id=target_class.id if target_class else None,
        ))
    db.flush()
    audit.record(db, principal, "progression.run_created", "progression_run", run.id,
                 institution_id=run.institution_id, details={"pupils": len(memberships)})
    return run


def update_decision(db: Session, principal, decision: m.ProgressionDecision, outcome: str,
                    target_class_id: uuid.UUID | None, note: str | None) -> m.ProgressionDecision:
    run = db.get(m.ProgressionRun, decision.run_id)
    if run.status != "DRAFT":
        raise conflict("Decisions can only be changed while the run is in draft")
    mem = db.get(m.ClassMembership, decision.from_membership_id)
    to_year = db.get(m.AcademicYear, run.to_academic_year_id)
    if outcome == "PROMOTE":
        target_yg = next_year_group(db, mem.year_group)
    elif outcome == "REPEAT":
        target_yg = mem.year_group
    elif outcome == "ACCELERATE":
        nxt = next_year_group(db, mem.year_group)
        target_yg = next_year_group(db, nxt) if nxt else None
    elif outcome in {"LEAVE", "HOLD"}:
        target_yg = None
    else:
        raise bad_request("Unknown outcome")
    if outcome in {"PROMOTE", "REPEAT", "ACCELERATE"} and target_yg is None:
        raise bad_request("No year group available for that outcome")
    target_class = None
    if target_class_id:
        target_class = db.get(m.SchoolClass, target_class_id)
        if target_class is None or target_class.academic_year_id != to_year.id or target_class.year_group_id != (
            target_yg.id if target_yg else None
        ):
            raise bad_request("Target class must be in the target year group of the new academic year")
    elif target_yg:
        target_class = _matching_class(db, to_year, target_yg, mem.school_class.name if mem.school_class else None)
    decision.outcome = outcome
    decision.target_year_group_id = target_yg.id if target_yg else None
    decision.target_class_id = target_class.id if target_class else None
    decision.note = note
    decision.reviewed = True
    db.flush()
    audit.record(db, principal, "progression.decision_updated", "progression_decision", decision.id,
                 student_id=decision.student_id, institution_id=run.institution_id,
                 details={"outcome": outcome, "note": note})
    return decision


def approve_run(db: Session, principal, run: m.ProgressionRun) -> None:
    if run.status != "DRAFT":
        raise conflict("Only draft runs can be approved")
    run.status = "APPROVED"
    run.approved_by_id = principal.id
    run.approved_at = datetime.now(UTC)
    audit.record(db, principal, "progression.approved", "progression_run", run.id, institution_id=run.institution_id)


def apply_run(db: Session, principal, run: m.ProgressionRun, make_target_current: bool = True) -> dict[str, int]:
    """Close each child's placement for the old year and open a new one. Old rows are preserved."""
    from app.services import leaving as leaving_service

    if run.status != "APPROVED":
        raise conflict("Run must be approved before it is applied")
    from_year = db.get(m.AcademicYear, run.from_academic_year_id)
    to_year = db.get(m.AcademicYear, run.to_academic_year_id)
    counts = {"promoted": 0, "repeated": 0, "accelerated": 0, "left": 0, "held": 0}
    decisions = db.scalars(select(m.ProgressionDecision).where(m.ProgressionDecision.run_id == run.id)).all()
    for d in decisions:
        mem = db.get(m.ClassMembership, d.from_membership_id)
        if mem.status != "ACTIVE":
            continue  # pupil moved or left after the run was drafted
        if d.outcome == "HOLD":
            counts["held"] += 1
            continue
        if d.outcome == "LEAVE":
            enrolment = db.get(m.Enrolment, d.enrolment_id)
            yg_phase = mem.year_group.phase
            reason = {"PRIMARY": "COMPLETED_PRIMARY", "SECONDARY": "COMPLETED_SECONDARY",
                      "SIXTH_FORM": "COMPLETED_SIXTH_FORM"}.get(yg_phase, "OTHER")
            leaving_service.record_leaving(db, principal, enrolment, from_year.end_date, reason,
                                           destination_name=None, note="End-of-phase leaver via annual progression")
            counts["left"] += 1
            continue
        mem.status = "ENDED"
        mem.end_date = max(from_year.end_date, mem.start_date)
        mem.end_reason = "PROGRESSION" if d.outcome != "REPEAT" else "REPEAT"
        db.flush()
        db.add(m.ClassMembership(
            student_id=d.student_id, enrolment_id=d.enrolment_id, institution_id=run.institution_id,
            academic_year_id=to_year.id, year_group_id=d.target_year_group_id, class_id=d.target_class_id,
            start_date=to_year.start_date, status="ACTIVE",
            placement_reason="REPEAT" if d.outcome == "REPEAT" else "PROGRESSION",
        ))
        counts[{"PROMOTE": "promoted", "REPEAT": "repeated", "ACCELERATE": "accelerated"}[d.outcome]] += 1
    run.status = "APPLIED"
    run.applied_at = datetime.now(UTC)
    db.flush()
    if make_target_current:
        set_current(db, principal, to_year)
        from_year.status = "CLOSED"
    audit.record(db, principal, "progression.applied", "progression_run", run.id, institution_id=run.institution_id,
                 details=counts)
    return counts


def progression_overview(db: Session, run: m.ProgressionRun) -> dict[str, Any]:
    rows = db.execute(
        select(m.ProgressionDecision, m.Student, m.ClassMembership)
        .join(m.Student, m.Student.id == m.ProgressionDecision.student_id)
        .join(m.ClassMembership, m.ClassMembership.id == m.ProgressionDecision.from_membership_id)
        .where(m.ProgressionDecision.run_id == run.id)
        .order_by(m.Student.legal_surname)
    ).all()
    ygs = {y.id: y for y in db.scalars(select(m.YearGroup).where(m.YearGroup.institution_id == run.institution_id))}
    classes = {c.id: c for c in db.scalars(select(m.SchoolClass).where(
        m.SchoolClass.academic_year_id.in_([run.from_academic_year_id, run.to_academic_year_id])
    ))}
    out = []
    for d, s, mem in rows:
        out.append({
            "decision_id": str(d.id), "student_id": str(s.id), "child_id": s.child_id,
            "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}",
            "from_year_group": mem.year_group.name, "from_class": mem.school_class.name if mem.school_class else None,
            "outcome": d.outcome,
            "target_year_group": ygs[d.target_year_group_id].name if d.target_year_group_id else None,
            "target_class_id": str(d.target_class_id) if d.target_class_id else None,
            "target_class": classes[d.target_class_id].name if d.target_class_id in classes else None,
            "note": d.note, "reviewed": d.reviewed,
        })
    return {
        "id": str(run.id), "status": run.status,
        "from_academic_year_id": str(run.from_academic_year_id), "to_academic_year_id": str(run.to_academic_year_id),
        "decisions": out,
        "counts": {k: sum(1 for r in out if r["outcome"] == k) for k in ["PROMOTE", "REPEAT", "ACCELERATE", "LEAVE", "HOLD"]},
    }


def class_list(db: Session, academic_year_id: uuid.UUID) -> list[dict[str, Any]]:
    classes = db.scalars(select(m.SchoolClass).where(m.SchoolClass.academic_year_id == academic_year_id)).all()
    occ = dict(db.execute(
        select(m.ClassMembership.class_id, func.count())
        .where(m.ClassMembership.academic_year_id == academic_year_id, m.ClassMembership.status == "ACTIVE")
        .group_by(m.ClassMembership.class_id)
    ).all())
    teachers: dict[uuid.UUID, list[dict]] = {}
    for ta in db.scalars(select(m.TeacherAssignment).where(m.TeacherAssignment.class_id.in_([c.id for c in classes]))):
        teachers.setdefault(ta.class_id, []).append(
            {"id": str(ta.id), "user_id": str(ta.user_id), "name": ta.user.full_name, "role": ta.role}
        )
    return sorted(
        [
            {"id": str(c.id), "name": c.name, "year_group_id": str(c.year_group_id), "year_group": c.year_group.name,
             "year_group_ordinal": c.year_group.ordinal, "capacity": c.capacity, "room": c.room,
             "occupancy": occ.get(c.id, 0), "teachers": teachers.get(c.id, [])}
            for c in classes
        ],
        key=lambda c: (c["year_group_ordinal"], c["name"]),
    )


def school_days(start: date, end: date, terms: list[m.Term]) -> list[date]:
    """Weekdays that fall inside TERM periods."""
    days = []
    d = start
    term_ranges = [(t.start_date, t.end_date) for t in terms if t.term_type == "TERM"]
    while d <= end:
        if d.weekday() < 5 and any(a <= d <= b for a, b in term_ranges):
            days.append(d)
        d += timedelta(days=1)
    return days

"""The universal school register (multiple views) and central child search."""
from __future__ import annotations

import re
import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from app import models as m
from app.services.child_id import normalise_child_id
from app.services.common import age_on

VIEWS = [
    "complete", "year_group", "class", "teacher", "academic_year", "admission_date", "status", "historical",
    "recently_transferred", "recently_admitted", "leaving", "alumni",
]
SORTS = {"child_id", "surname", "date_of_birth", "year_group", "class", "registration_date", "status", "school"}


def _latest_membership_subquery(academic_year_id: uuid.UUID | None = None):
    q = select(m.ClassMembership).distinct(m.ClassMembership.enrolment_id)
    if academic_year_id:
        q = q.where(m.ClassMembership.academic_year_id == academic_year_id)
    q = q.order_by(m.ClassMembership.enrolment_id, m.ClassMembership.start_date.desc(),
                   m.ClassMembership.created_at.desc())
    return q.subquery()


def _text_filter(q: str):
    q = q.strip()
    cid = normalise_child_id(q)
    conds = [m.Student.child_id == q.upper()]
    if cid:
        conds.append(m.Student.child_id == cid)
        conds.append(m.Student.id.in_(select(m.StudentIdentifier.student_id).where(m.StudentIdentifier.value == cid)))
    like = f"%{q.lower()}%"
    conds += [
        func.lower(m.Student.legal_first_name).like(like), func.lower(m.Student.legal_surname).like(like),
        func.lower(m.Student.preferred_name).like(like),
        func.lower(func.concat(m.Student.legal_first_name, " ", m.Student.legal_surname)).like(like),
        func.lower(func.concat(m.Student.preferred_name, " ", m.Student.legal_surname)).like(like),
        m.Student.id.in_(select(m.StudentIdentifier.student_id).where(func.lower(m.StudentIdentifier.value) == q.lower())),
        func.lower(m.Student.child_id).like(like),
    ]
    return or_(*conds)


def register_query(
    db: Session, scope: set[uuid.UUID] | None, *, view: str = "complete", q: str | None = None,
    institution_id: uuid.UUID | None = None, year_group_id: uuid.UUID | None = None, class_id: uuid.UUID | None = None,
    teacher_id: uuid.UUID | None = None, academic_year_id: uuid.UUID | None = None, status: str | None = None,
    admitted_from: date | None = None, admitted_to: date | None = None, sort: str = "surname", direction: str = "asc",
    page: int = 1, page_size: int = 50, include_demo: bool = True,
) -> dict[str, Any]:
    if view == "alumni":
        return alumni_query(db, scope, q=q, institution_id=institution_id, page=page, page_size=page_size)
    mem_sq = _latest_membership_subquery(academic_year_id if view == "academic_year" or academic_year_id else None)
    mem = aliased(m.ClassMembership, mem_sq)
    yg = aliased(m.YearGroup)
    cls = aliased(m.SchoolClass)
    base: Select = (
        select(m.Enrolment, m.Student, mem, yg, cls, m.Institution)
        .join(m.Student, m.Student.id == m.Enrolment.student_id)
        .join(m.Institution, m.Institution.id == m.Enrolment.institution_id)
        .join(mem, mem.enrolment_id == m.Enrolment.id, isouter=view not in {"academic_year"} and not academic_year_id)
        .join(yg, yg.id == mem.year_group_id, isouter=True)
        .join(cls, cls.id == mem.class_id, isouter=True)
        .where(m.Student.status != "MERGED")
    )
    today = date.today()
    if scope is not None:
        base = base.where(m.Enrolment.institution_id.in_(scope or {uuid.uuid4()}))
    if institution_id:
        base = base.where(m.Enrolment.institution_id == institution_id)
    if view in {"complete", "year_group", "class", "teacher", "admission_date", "recently_admitted"}:
        base = base.where(m.Enrolment.status == "ACTIVE")
    if view == "recently_admitted":
        base = base.where(m.Enrolment.start_date >= today - timedelta(days=90))
    elif view == "recently_transferred":
        recent = today - timedelta(days=365)
        base = base.where(or_(
            and_(m.Enrolment.entry_route == "TRANSFER_IN", m.Enrolment.start_date >= recent),
            and_(m.Enrolment.status == "TRANSFERRED_OUT", m.Enrolment.end_date >= recent),
        ))
    elif view == "leaving":
        upcoming_leavers = select(m.ProgressionDecision.enrolment_id).join(m.ProgressionRun).where(
            m.ProgressionDecision.outcome == "LEAVE", m.ProgressionRun.status.in_(["DRAFT", "APPROVED"]))
        base = base.where(or_(
            and_(m.Enrolment.status != "ACTIVE", m.Enrolment.end_date >= today - timedelta(days=365)),
            m.Enrolment.id.in_(upcoming_leavers),
            and_(m.Enrolment.status == "ACTIVE", yg.is_final.is_(True)),
        ))
    if status:
        base = base.where(or_(m.Enrolment.status == status, m.Student.status == status))
    if year_group_id:
        base = base.where(mem.year_group_id == year_group_id)
    if class_id:
        base = base.where(mem.class_id == class_id)
    if teacher_id:
        base = base.where(mem.class_id.in_(select(m.TeacherAssignment.class_id).where(
            m.TeacherAssignment.user_id == teacher_id)))
    if admitted_from:
        base = base.where(m.Enrolment.start_date >= admitted_from)
    if admitted_to:
        base = base.where(m.Enrolment.start_date <= admitted_to)
    if q:
        base = base.where(_text_filter(q))
    if not include_demo:
        base = base.where(m.Student.is_demo.is_(False))

    total = db.scalar(select(func.count()).select_from(base.order_by(None).subquery()))
    sort_col = {
        "child_id": m.Student.child_id, "surname": func.lower(m.Student.legal_surname),
        "date_of_birth": m.Student.date_of_birth, "year_group": yg.ordinal, "class": cls.name,
        "registration_date": m.Enrolment.start_date, "status": m.Enrolment.status, "school": m.Institution.name,
    }.get(sort if sort in SORTS else "surname")
    order = [sort_col.desc().nulls_last() if direction == "desc" else sort_col.asc().nulls_last()]
    if sort != "surname":
        order.append(func.lower(m.Student.legal_surname))
    order.append(m.Student.child_id)
    page = max(page, 1)
    page_size = min(max(page_size, 1), 500)
    rows = db.execute(base.order_by(*order).offset((page - 1) * page_size).limit(page_size)).all()

    enrolment_ids = [r[0].id for r in rows]
    marks: dict[uuid.UUID, dict[str, str]] = {}
    if enrolment_ids:
        for rec, code in db.execute(
            select(m.AttendanceRecord, m.AttendanceCode).join(m.AttendanceCode)
            .where(m.AttendanceRecord.enrolment_id.in_(enrolment_ids), m.AttendanceRecord.date == today)
        ):
            marks.setdefault(rec.enrolment_id, {})[rec.session] = code.code
    teachers: dict[uuid.UUID, str] = {}
    class_ids = [r[4].id for r in rows if r[4]]
    if class_ids:
        for ta in db.scalars(select(m.TeacherAssignment).where(
            m.TeacherAssignment.class_id.in_(class_ids), m.TeacherAssignment.role == "CLASS_TEACHER")):
            teachers[ta.class_id] = ta.user.full_name
    items = []
    for enrolment, s, membership, year_group, school_class, inst in rows:
        mk = marks.get(enrolment.id, {})
        items.append({
            "student_id": str(s.id), "child_id": s.child_id, "enrolment_id": str(enrolment.id),
            "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}",
            "legal_first_name": s.legal_first_name, "legal_surname": s.legal_surname,
            "date_of_birth": s.date_of_birth.isoformat(), "age": age_on(s.date_of_birth),
            "year_group": year_group.name if year_group else None,
            "year_group_id": str(year_group.id) if year_group else None,
            "class_name": school_class.name if school_class else None,
            "class_id": str(school_class.id) if school_class else None,
            "class_teacher": teachers.get(school_class.id) if school_class else None,
            "academic_year_id": str(membership.academic_year_id) if membership else None,
            "registration_date": enrolment.start_date.isoformat(),
            "original_registration_date": s.original_registration_date.isoformat(),
            "leaving_date": enrolment.end_date.isoformat() if enrolment.end_date else None,
            "enrolment_status": enrolment.status, "student_status": s.status,
            "entry_route": enrolment.entry_route, "enrolment_type": enrolment.enrolment_type,
            "attendance_today": {"AM": mk.get("AM"), "PM": mk.get("PM")},
            "school": inst.name, "institution_id": str(inst.id), "admission_number": enrolment.admission_number,
            "is_demo": s.is_demo,
        })
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def alumni_query(db: Session, scope: set[uuid.UUID] | None, *, q: str | None = None,
                 institution_id: uuid.UUID | None = None, leaving_year: int | None = None, page: int = 1,
                 page_size: int = 50) -> dict[str, Any]:
    base = (
        select(m.AlumniRecord, m.Student, m.Institution, m.LeavingRecord)
        .join(m.Student, m.Student.id == m.AlumniRecord.student_id)
        .join(m.Institution, m.Institution.id == m.AlumniRecord.institution_id)
        .join(m.LeavingRecord, m.LeavingRecord.id == m.AlumniRecord.leaving_record_id)
    )
    if scope is not None:
        base = base.where(m.AlumniRecord.institution_id.in_(scope or {uuid.uuid4()}))
    if institution_id:
        base = base.where(m.AlumniRecord.institution_id == institution_id)
    if leaving_year:
        base = base.where(m.AlumniRecord.leaving_year == leaving_year)
    if q:
        base = base.where(_text_filter(q))
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.execute(
        base.order_by(m.AlumniRecord.leaving_year.desc(), m.Student.legal_surname)
        .offset((max(page, 1) - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total, "page": page, "page_size": page_size,
        "items": [{
            "alumni_id": str(a.id), "student_id": str(s.id), "child_id": s.child_id,
            "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}",
            "date_of_birth": s.date_of_birth.isoformat(), "school": inst.name, "institution_id": str(inst.id),
            "cohort": a.cohort_label, "leaving_year": a.leaving_year, "final_year_group": a.final_year_group_name,
            "leaving_date": lr.leaving_date.isoformat(), "leaving_reason": lr.leaving_reason,
            "destination": lr.destination_name, "contact_consent": a.contact_consent, "student_status": s.status,
            "is_demo": s.is_demo,
        } for a, s, inst, lr in rows],
    }


def search_students(db: Session, scope: set[uuid.UUID] | None, *, q: str | None = None,
                    date_of_birth: date | None = None, institution_id: uuid.UUID | None = None,
                    year_group_id: uuid.UUID | None = None, class_id: uuid.UUID | None = None,
                    include_former: bool = True, limit: int = 50) -> list[dict[str, Any]]:
    """Central lookup across every child the user may access (current and former pupils)."""
    query = select(m.Student)
    if scope is not None:
        query = query.where(m.Student.id.in_(
            select(m.Enrolment.student_id).where(m.Enrolment.institution_id.in_(scope or {uuid.uuid4()}))))
    exact_redirect: dict[uuid.UUID, str] = {}
    if q:
        q = q.strip()
        cid = normalise_child_id(q)
        prev_name = select(m.StudentIdentityHistory.student_id).where(
            m.StudentIdentityHistory.field_name.in_(["legal_surname", "legal_first_name", "middle_names"]),
            func.lower(m.StudentIdentityHistory.old_value).like(f"%{q.lower()}%"),
        )
        date_match = None
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", q):
            try:
                date_match = date.fromisoformat(q)
            except ValueError:
                date_match = None
        conds = [_text_filter(q), m.Student.id.in_(prev_name)]
        if date_match:
            conds.append(m.Student.date_of_birth == date_match)
        query = query.where(or_(*conds))
        if cid:
            for sid, val, _itype in db.execute(select(
                m.StudentIdentifier.student_id, m.StudentIdentifier.value, m.StudentIdentifier.identifier_type
            ).where(m.StudentIdentifier.value == cid, m.StudentIdentifier.identifier_type == "LEGACY")):
                exact_redirect[sid] = val
    if date_of_birth:
        query = query.where(m.Student.date_of_birth == date_of_birth)
    if not include_former:
        query = query.where(m.Student.status == "ACTIVE")
    query = query.where(m.Student.status != "MERGED")
    mem_sq = _latest_membership_subquery()
    mem = aliased(m.ClassMembership, mem_sq)
    if institution_id or year_group_id or class_id:
        sub = select(mem.student_id)
        if institution_id:
            sub = sub.where(mem.institution_id == institution_id)
        if year_group_id:
            sub = sub.where(mem.year_group_id == year_group_id)
        if class_id:
            sub = sub.where(mem.class_id == class_id)
        query = query.where(m.Student.id.in_(sub))
    students = db.scalars(query.order_by(m.Student.legal_surname, m.Student.legal_first_name).limit(limit)).all()
    current = current_placements(db, [s.id for s in students])
    out = []
    for s in students:
        c = current.get(s.id, {})
        out.append({
            "student_id": str(s.id), "child_id": s.child_id,
            "name": f"{s.preferred_name or s.legal_first_name} {s.legal_surname}",
            "legal_name": " ".join(x for x in [s.legal_first_name, s.middle_names, s.legal_surname] if x),
            "date_of_birth": s.date_of_birth.isoformat(), "age": age_on(s.date_of_birth), "status": s.status,
            "school": c.get("school"), "year_group": c.get("year_group"), "class_name": c.get("class_name"),
            "admission_number": c.get("admission_number"), "is_demo": s.is_demo,
            "matched_retired_id": exact_redirect.get(s.id),
            "exact_child_id_match": bool(q and normalise_child_id(q) == s.child_id),
        })
    out.sort(key=lambda r: not (r["exact_child_id_match"] or r["matched_retired_id"]))
    return out


def current_placements(db: Session, student_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    if not student_ids:
        return {}
    mem_sq = _latest_membership_subquery()
    mem = aliased(m.ClassMembership, mem_sq)
    rows = db.execute(
        select(mem, m.Enrolment, m.Institution, m.YearGroup, m.SchoolClass, m.AcademicYear)
        .join(m.Enrolment, m.Enrolment.id == mem.enrolment_id)
        .join(m.Institution, m.Institution.id == mem.institution_id)
        .join(m.YearGroup, m.YearGroup.id == mem.year_group_id)
        .join(m.AcademicYear, m.AcademicYear.id == mem.academic_year_id)
        .join(m.SchoolClass, m.SchoolClass.id == mem.class_id, isouter=True)
        .where(mem.student_id.in_(student_ids))
        .order_by(m.Enrolment.status == "ACTIVE", mem.start_date)
    ).all()
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for membership, enrolment, inst, yg, cls, year in rows:
        # Later rows (active, most recent) overwrite earlier ones.
        if enrolment.enrolment_type != "MAIN" and membership.student_id in out:
            continue
        out[membership.student_id] = {
            "school": inst.name, "institution_id": str(inst.id), "year_group": yg.name, "year_group_id": str(yg.id),
            "class_name": cls.name if cls else None, "class_id": str(cls.id) if cls else None,
            "academic_year": year.label, "academic_year_id": str(year.id),
            "admission_number": enrolment.admission_number, "enrolment_id": str(enrolment.id),
            "enrolment_status": enrolment.status, "enrolment_start": enrolment.start_date.isoformat(),
        }
    return out

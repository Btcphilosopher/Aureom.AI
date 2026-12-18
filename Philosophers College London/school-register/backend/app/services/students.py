"""Student identity lifecycle: registration, identity correction, enrolment and placements."""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.services import audit
from app.services.child_id import allocate_child_id, scheme_for_institution
from app.services.common import bad_request, conflict, next_admission_number

IDENTITY_FIELDS = [
    "legal_first_name", "middle_names", "legal_surname", "preferred_name", "date_of_birth", "preferred_language",
    "address_line1", "address_line2", "town", "postcode", "country",
]
NAME_FIELDS = {"legal_first_name", "middle_names", "legal_surname"}


def create_student(db: Session, principal, institution: m.Institution | None, data: dict[str, Any],
                   registration_date: date | None = None, is_demo: bool = False) -> m.Student:
    """Create the permanent identity record and issue a Child ID."""
    dob = data["date_of_birth"]
    if dob > date.today():
        raise bad_request("Date of birth cannot be in the future")
    scheme = scheme_for_institution(db, institution)
    child_id, scheme = allocate_child_id(db, scheme.id)
    student = m.Student(
        child_id=child_id,
        id_scheme_id=scheme.id,
        original_registration_date=registration_date or date.today(),
        status="ACTIVE",
        is_demo=is_demo,
        created_by_id=principal.id if principal else None,
        **{k: data.get(k) for k in IDENTITY_FIELDS if k in data},
    )
    db.add(student)
    db.flush()
    db.add(m.StudentIdentifier(
        student_id=student.id, identifier_type="CHILD_ID", value=child_id,
        institution_id=institution.id if institution else None,
    ))
    db.add(m.StudentIdentityHistory(
        student_id=student.id, field_name="record", new_value=child_id, change_type="CREATE",
        reason="Initial registration; permanent Child ID issued", changed_by_id=principal.id if principal else None,
    ))
    audit.record(db, principal, "student.create", "student", student.id, student_id=student.id,
                 institution_id=institution.id if institution else None, details={"child_id": child_id})
    return student


def update_identity(db: Session, principal, student: m.Student, changes: dict[str, Any], reason: str,
                    change_type: str = "UPDATE", evidence: str | None = None) -> list[str]:
    if not reason or len(reason.strip()) < 5:
        raise bad_request("A reason is required for identity changes")
    if change_type not in {"UPDATE", "CORRECTION", "NAME_CHANGE"}:
        raise bad_request("Invalid change type")
    changed: list[str] = []
    for field, new in changes.items():
        if field not in IDENTITY_FIELDS:
            raise bad_request(f"Field '{field}' cannot be changed here")
        old = getattr(student, field)
        if old == new:
            continue
        if field == "date_of_birth" and new > date.today():
            raise bad_request("Date of birth cannot be in the future")
        db.add(m.StudentIdentityHistory(
            student_id=student.id, field_name=field,
            old_value=old.isoformat() if isinstance(old, date) else old,
            new_value=new.isoformat() if isinstance(new, date) else new,
            change_type=change_type, reason=reason, evidence=evidence,
            changed_by_id=principal.id,
        ))
        setattr(student, field, new)
        changed.append(field)
    if changed:
        audit.record(db, principal, "student.identity_update", "student", student.id, student_id=student.id,
                     details={"fields": changed, "change_type": change_type, "reason": reason})
    return changed


def previous_names(db: Session, student_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(m.StudentIdentityHistory)
        .where(m.StudentIdentityHistory.student_id == student_id, m.StudentIdentityHistory.field_name.in_(NAME_FIELDS))
        .order_by(m.StudentIdentityHistory.changed_at)
    ).all()
    return [
        {"field": r.field_name, "previous_value": r.old_value, "changed_to": r.new_value,
         "changed_at": r.changed_at.isoformat(), "change_type": r.change_type}
        for r in rows if r.old_value
    ]


# ---- enrolment & placements ----------------------------------------------------------------
def active_main_enrolment(db: Session, student_id: uuid.UUID) -> m.Enrolment | None:
    return db.scalar(
        select(m.Enrolment).where(
            m.Enrolment.student_id == student_id, m.Enrolment.status == "ACTIVE", m.Enrolment.enrolment_type == "MAIN"
        )
    )


def active_membership(db: Session, enrolment_id: uuid.UUID) -> m.ClassMembership | None:
    return db.scalar(
        select(m.ClassMembership).where(m.ClassMembership.enrolment_id == enrolment_id, m.ClassMembership.status == "ACTIVE")
    )


def _validate_placement(db: Session, institution_id: uuid.UUID, academic_year: m.AcademicYear,
                        year_group: m.YearGroup, school_class: m.SchoolClass | None) -> None:
    if academic_year.institution_id != institution_id:
        raise bad_request("Academic year does not belong to this school")
    if year_group.institution_id != institution_id:
        raise bad_request("Year group does not belong to this school")
    if school_class is not None:
        if school_class.academic_year_id != academic_year.id or school_class.year_group_id != year_group.id:
            raise bad_request("Class does not match the selected academic year and year group")


def class_occupancy(db: Session, class_id: uuid.UUID) -> int:
    from sqlalchemy import func

    return db.scalar(
        select(func.count()).select_from(m.ClassMembership).where(
            m.ClassMembership.class_id == class_id, m.ClassMembership.status == "ACTIVE"
        )
    ) or 0


def enrol(
    db: Session, principal, student: m.Student, institution: m.Institution, start_date: date,
    academic_year: m.AcademicYear, year_group: m.YearGroup, school_class: m.SchoolClass | None,
    entry_route: str = "ADMISSION", enrolment_type: str = "MAIN", admission_id: uuid.UUID | None = None,
    transfer_in_id: uuid.UUID | None = None, placement_reason: str = "ADMISSION", allow_over_capacity: bool = False,
) -> m.Enrolment:
    if enrolment_type == "MAIN" and active_main_enrolment(db, student.id):
        raise conflict(f"{student.child_id} already has an active enrolment; transfer or leave it first")
    _validate_placement(db, institution.id, academic_year, year_group, school_class)
    if school_class and not allow_over_capacity and class_occupancy(db, school_class.id) >= school_class.capacity:
        raise conflict(f"Class {school_class.name} is at capacity ({school_class.capacity})")
    enrolment = m.Enrolment(
        student_id=student.id, institution_id=institution.id,
        admission_number=next_admission_number(db, institution), enrolment_type=enrolment_type,
        entry_route=entry_route, start_date=start_date, status="ACTIVE", admission_id=admission_id,
        transfer_in_id=transfer_in_id,
    )
    db.add(enrolment)
    db.flush()
    db.add(m.StudentIdentifier(
        student_id=student.id, identifier_type="ADMISSION_NUMBER", value=enrolment.admission_number,
        institution_id=institution.id,
    ))
    db.add(m.ClassMembership(
        student_id=student.id, enrolment_id=enrolment.id, institution_id=institution.id,
        academic_year_id=academic_year.id, year_group_id=year_group.id,
        class_id=school_class.id if school_class else None, start_date=max(start_date, academic_year.start_date),
        status="ACTIVE", placement_reason=placement_reason,
    ))
    if student.status in {"LEFT", "ALUMNI", "INACTIVE"} and enrolment_type == "MAIN":
        db.add(m.StudentIdentityHistory(
            student_id=student.id, field_name="status", old_value=student.status, new_value="ACTIVE",
            change_type="UPDATE", reason=f"Re-enrolled at {institution.name}", changed_by_id=principal.id if principal else None,
        ))
        student.status = "ACTIVE"
    db.flush()
    audit.record(db, principal, "enrolment.create", "enrolment", enrolment.id, student_id=student.id,
                 institution_id=institution.id,
                 details={"admission_number": enrolment.admission_number, "route": entry_route, "type": enrolment_type})
    return enrolment


def change_placement(
    db: Session, principal, enrolment: m.Enrolment, effective: date, year_group: m.YearGroup,
    school_class: m.SchoolClass | None, reason: str,
) -> m.ClassMembership:
    """Move a child to another class or year group within the same academic year, preserving history."""
    if enrolment.status != "ACTIVE":
        raise conflict("Enrolment is not active")
    current = active_membership(db, enrolment.id)
    if current is None:
        raise conflict("No active placement to change")
    academic_year = db.get(m.AcademicYear, current.academic_year_id)
    _validate_placement(db, enrolment.institution_id, academic_year, year_group, school_class)
    if effective < current.start_date:
        raise bad_request("Effective date precedes the current placement")
    if current.year_group_id == year_group.id and current.class_id == (school_class.id if school_class else None):
        raise bad_request("The child is already in this placement")
    if school_class and class_occupancy(db, school_class.id) >= school_class.capacity:
        raise conflict(f"Class {school_class.name} is at capacity")
    placement_reason = "CLASS_CHANGE" if current.year_group_id == year_group.id else "YEAR_GROUP_CHANGE"
    current.status = "ENDED"
    # The old placement covers days up to the day before the change takes effect.
    current.end_date = max(current.start_date, effective - timedelta(days=1))
    current.end_reason = placement_reason
    db.flush()
    new = m.ClassMembership(
        student_id=enrolment.student_id, enrolment_id=enrolment.id, institution_id=enrolment.institution_id,
        academic_year_id=academic_year.id, year_group_id=year_group.id,
        class_id=school_class.id if school_class else None, start_date=effective, status="ACTIVE",
        placement_reason=placement_reason,
    )
    db.add(new)
    db.flush()
    audit.record(db, principal, "placement.change", "class_membership", new.id, student_id=enrolment.student_id,
                 institution_id=enrolment.institution_id,
                 details={"reason": reason, "type": placement_reason, "from_class": str(current.class_id),
                          "to_class": str(new.class_id)})
    return new


def close_enrolment(db: Session, enrolment: m.Enrolment, end: date, status: str, end_reason: str) -> None:
    if enrolment.status != "ACTIVE":
        raise conflict("Enrolment is already closed")
    if end < enrolment.start_date:
        raise bad_request("End date precedes enrolment start")
    membership = active_membership(db, enrolment.id)
    if membership:
        membership.status = "ENDED"
        membership.end_date = max(end, membership.start_date)
        membership.end_reason = end_reason
    enrolment.status = status
    enrolment.end_date = end
    db.flush()


def refresh_student_status(db: Session, principal, student: m.Student, if_none_active: str) -> None:
    has_active = db.scalar(
        select(m.Enrolment.id).where(m.Enrolment.student_id == student.id, m.Enrolment.status == "ACTIVE").limit(1)
    )
    new = "ACTIVE" if has_active else if_none_active
    if new != student.status:
        db.add(m.StudentIdentityHistory(
            student_id=student.id, field_name="status", old_value=student.status, new_value=new,
            change_type="UPDATE", reason="Registration status recalculated after enrolment change",
            changed_by_id=principal.id if principal else None,
        ))
        student.status = new

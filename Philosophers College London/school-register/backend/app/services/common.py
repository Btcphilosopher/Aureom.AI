from __future__ import annotations

import uuid
from datetime import date
from typing import TypeVar

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import models as m

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], ident, label: str | None = None) -> T:
    try:
        key = ident if isinstance(ident, (uuid.UUID, int)) else uuid.UUID(str(ident))
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{label or model.__name__} not found") from None
    obj = db.get(model, key)
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{label or model.__name__} not found")
    return obj


def bad_request(message: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, message)


def conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def next_reference(db: Session, sequence: str, prefix: str) -> str:
    """Human-readable references from PostgreSQL sequences, e.g. ADM-2026-000123."""
    value = db.scalar(text(f"SELECT nextval('{sequence}')"))
    return f"{prefix}-{date.today().year}-{value:06d}"


def next_admission_number(db: Session, institution: m.Institution) -> str:
    # Lock the institution row so concurrent enrolments cannot collide.
    db.execute(select(m.Institution.id).where(m.Institution.id == institution.id).with_for_update())
    count = db.scalar(select(func.count()).select_from(m.Enrolment).where(m.Enrolment.institution_id == institution.id))
    n = (count or 0) + 1
    while True:
        candidate = f"{institution.code}-{n:05d}"
        if not db.scalar(
            select(m.Enrolment.id).where(
                m.Enrolment.institution_id == institution.id, m.Enrolment.admission_number == candidate
            )
        ):
            return candidate
        n += 1


def age_on(dob: date, on: date | None = None) -> int:
    on = on or date.today()
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def display_name(s: m.Student) -> str:
    first = s.preferred_name or s.legal_first_name
    return f"{first} {s.legal_surname}"


def current_academic_year(db: Session, institution_id: uuid.UUID) -> m.AcademicYear | None:
    return db.scalar(
        select(m.AcademicYear).where(m.AcademicYear.institution_id == institution_id, m.AcademicYear.status == "CURRENT")
    )


def academic_year_for_date(db: Session, institution_id: uuid.UUID, on: date) -> m.AcademicYear | None:
    return db.scalar(
        select(m.AcademicYear).where(
            m.AcademicYear.institution_id == institution_id,
            m.AcademicYear.start_date <= on,
            m.AcademicYear.end_date >= on,
        )
    )

"""Permanent Child ID generation.

Guarantees:
  * Uniqueness — the scheme row is locked (SELECT ... FOR UPDATE) while a number is
    allocated, and `students.child_id` plus `student_identifiers` carry unique indexes.
  * Never reassigned — students are never hard-deleted; merged records keep their ID
    as a LEGACY identifier, and identifier rows are never removed.
  * Immutable — a database trigger rejects any UPDATE of `students.child_id`.
  * Not derived from personal data — the number is sequential or CSPRNG-random.
"""
from __future__ import annotations

import re
import secrets

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app import models as m


def luhn_check_digit(number: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)


def luhn_valid(number_with_check: str) -> bool:
    return luhn_check_digit(number_with_check[:-1]) == number_with_check[-1]


def format_child_id(scheme: m.IdScheme, value: int) -> str:
    body = str(value).zfill(scheme.digits)
    if scheme.check_digit:
        body += luhn_check_digit(body)
    return f"{scheme.prefix}{scheme.separator}{body}"


def default_scheme(db: Session) -> m.IdScheme:
    scheme = db.scalar(select(m.IdScheme).where(m.IdScheme.is_default.is_(True)))
    if scheme is None:
        scheme = db.scalar(select(m.IdScheme).order_by(m.IdScheme.created_at))
    if scheme is None:
        raise RuntimeError("No Child ID scheme configured")
    return scheme


def scheme_for_institution(db: Session, institution: m.Institution | None) -> m.IdScheme:
    if institution is not None and institution.id_scheme_id:
        return db.get(m.IdScheme, institution.id_scheme_id)
    return default_scheme(db)


def allocate_child_id(db: Session, scheme_id) -> tuple[str, m.IdScheme]:
    """Allocate the next Child ID under a scheme. Must run inside the caller's transaction."""
    scheme = db.execute(select(m.IdScheme).where(m.IdScheme.id == scheme_id).with_for_update()).scalar_one()
    capacity = 10**scheme.digits - 1
    if scheme.issued_count >= capacity:
        raise RuntimeError(f"Child ID scheme {scheme.prefix} is exhausted")
    for _ in range(1000):
        if scheme.allocation == "RANDOM":
            value = secrets.randbelow(capacity) + 1
        else:
            value = scheme.next_value
            scheme.next_value += 1
        candidate = format_child_id(scheme, value)
        taken = db.scalar(
            select(
                exists().where(m.StudentIdentifier.identifier_type == "CHILD_ID", m.StudentIdentifier.value == candidate)
            )
        ) or db.scalar(select(exists().where(m.Student.child_id == candidate)))
        if not taken:
            scheme.issued_count += 1
            db.flush()
            return candidate, scheme
    raise RuntimeError("Could not allocate a unique Child ID")


# With a separator the prefix may contain digits; without one, the prefix is the leading letters.
_ID_RE_SEP = re.compile(r"^([A-Z][A-Z0-9]{1,9})[-/](\d{4,15})$")
_ID_RE_BARE = re.compile(r"^([A-Z]{2,10})(\d{4,15})$")


def normalise_child_id(text: str) -> str | None:
    """Accept common user input variants (lowercase, spaces, missing separator) and canonicalise."""
    candidate = re.sub(r"\s+", "-", text.strip().upper())
    match = _ID_RE_SEP.match(candidate) or _ID_RE_BARE.match(candidate)
    if not match:
        return None
    return f"{match.group(1)}-{match.group(2)}"


def looks_like_child_id(text: str) -> bool:
    return normalise_child_id(text) is not None

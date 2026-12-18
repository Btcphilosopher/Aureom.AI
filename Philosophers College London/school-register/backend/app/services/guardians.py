"""Parent/guardian records and relationship history."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import audit
from app.services.common import bad_request, conflict

GUARDIAN_FIELDS = [
    "title", "first_name", "surname", "email", "phone_primary", "phone_secondary", "address_line1", "address_line2",
    "town", "postcode", "preferred_contact_method", "preferred_language",
]
REL_FIELDS = [
    "relationship_type", "has_parental_responsibility", "is_emergency_contact", "contact_priority", "can_collect",
    "lives_with_child", "receives_correspondence", "contact_restrictions", "legal_order_note",
]


def find_existing(db: Session, data: dict[str, Any]) -> m.ParentGuardian | None:
    """Reuse an existing adult record (e.g. siblings) when email or name+phone match exactly."""
    if data.get("email"):
        g = db.scalar(select(m.ParentGuardian).where(func.lower(m.ParentGuardian.email) == data["email"].lower()))
        if g:
            return g
    if data.get("phone_primary"):
        return db.scalar(select(m.ParentGuardian).where(
            func.lower(m.ParentGuardian.surname) == (data.get("surname") or "").lower(),
            func.lower(m.ParentGuardian.first_name) == (data.get("first_name") or "").lower(),
            m.ParentGuardian.phone_primary == data["phone_primary"],
        ))
    return None


def create_guardian(db: Session, principal, data: dict[str, Any], is_demo: bool = False) -> m.ParentGuardian:
    g = m.ParentGuardian(is_demo=is_demo, **{k: data.get(k) for k in GUARDIAN_FIELDS if data.get(k) is not None})
    db.add(g)
    db.flush()
    audit.record(db, principal, "guardian.create", "parent_guardian", g.id)
    return g


def link(db: Session, principal, student: m.Student, guardian: m.ParentGuardian, data: dict[str, Any],
         valid_from: date | None = None) -> m.StudentGuardianRelationship:
    existing = db.scalar(select(m.StudentGuardianRelationship).where(
        m.StudentGuardianRelationship.student_id == student.id,
        m.StudentGuardianRelationship.guardian_id == guardian.id,
        m.StudentGuardianRelationship.valid_to.is_(None),
    ))
    if existing:
        raise conflict("This adult is already linked to the child")
    if not data.get("relationship_type"):
        raise bad_request("Relationship to the child is required")
    rel = m.StudentGuardianRelationship(
        student_id=student.id, guardian_id=guardian.id, valid_from=valid_from or date.today(),
        **{k: data[k] for k in REL_FIELDS if k in data and data[k] is not None},
    )
    db.add(rel)
    db.flush()
    audit.record(db, principal, "guardian.link", "student_guardian_relationship", rel.id, student_id=student.id,
                 details={"guardian_id": str(guardian.id), "relationship": rel.relationship_type})
    return rel


def link_from_application(db: Session, principal, student: m.Student, g: dict[str, Any], valid_from: date,
                          is_demo: bool = False) -> m.StudentGuardianRelationship:
    guardian = find_existing(db, g) or create_guardian(db, principal, g, is_demo=is_demo)
    existing = db.scalar(select(m.StudentGuardianRelationship).where(
        m.StudentGuardianRelationship.student_id == student.id,
        m.StudentGuardianRelationship.guardian_id == guardian.id,
        m.StudentGuardianRelationship.valid_to.is_(None),
    ))
    if existing:  # readmission: the adult is already linked; keep the existing relationship and its history
        return existing
    data = {k: g.get(k) for k in REL_FIELDS}
    data["relationship_type"] = g.get("relationship_type") or "Parent"
    return link(db, principal, student, guardian, data, valid_from)


def update_relationship(db: Session, principal, rel: m.StudentGuardianRelationship, data: dict[str, Any]) -> None:
    if rel.valid_to is not None:
        raise conflict("This relationship has ended; create a new one instead")
    changed = []
    for k in REL_FIELDS:
        if k in data and getattr(rel, k) != data[k]:
            setattr(rel, k, data[k])
            changed.append(k)
    audit.record(db, principal, "guardian.relationship_update", "student_guardian_relationship", rel.id,
                 student_id=rel.student_id, details={"fields": changed})


def end_relationship(db: Session, principal, rel: m.StudentGuardianRelationship, end: date, reason: str) -> None:
    if rel.valid_to is not None:
        raise conflict("Relationship already ended")
    if not reason:
        raise bad_request("A reason is required")
    if end < rel.valid_from:
        raise bad_request("End date precedes start date")
    rel.valid_to = end
    rel.end_reason = reason
    audit.record(db, principal, "guardian.relationship_end", "student_guardian_relationship", rel.id,
                 student_id=rel.student_id, details={"reason": reason})


def update_guardian(db: Session, principal, g: m.ParentGuardian, data: dict[str, Any]) -> None:
    changed = []
    for k in GUARDIAN_FIELDS:
        if k in data and getattr(g, k) != data[k]:
            setattr(g, k, data[k])
            changed.append(k)
    audit.record(db, principal, "guardian.update", "parent_guardian", g.id, details={"fields": changed})


def serialize_relationship(rel: m.StudentGuardianRelationship, sensitive: bool) -> dict[str, Any]:
    g = rel.guardian
    out = {
        "id": str(rel.id), "guardian_id": str(g.id), "title": g.title, "first_name": g.first_name,
        "surname": g.surname, "email": g.email, "phone_primary": g.phone_primary, "phone_secondary": g.phone_secondary,
        "address_line1": g.address_line1, "town": g.town, "postcode": g.postcode,
        "preferred_contact_method": g.preferred_contact_method, "preferred_language": g.preferred_language,
        "relationship_type": rel.relationship_type, "has_parental_responsibility": rel.has_parental_responsibility,
        "is_emergency_contact": rel.is_emergency_contact, "contact_priority": rel.contact_priority,
        "can_collect": rel.can_collect, "lives_with_child": rel.lives_with_child,
        "receives_correspondence": rel.receives_correspondence, "valid_from": rel.valid_from.isoformat(),
        "valid_to": rel.valid_to.isoformat() if rel.valid_to else None, "end_reason": rel.end_reason,
        "active": rel.valid_to is None, "has_restrictions": bool(rel.contact_restrictions or rel.legal_order_note),
    }
    if sensitive:
        out["contact_restrictions"] = rel.contact_restrictions
        out["legal_order_note"] = rel.legal_order_note
    return out


def children_of(db: Session, guardian_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        select(m.StudentGuardianRelationship, m.Student)
        .join(m.Student, m.Student.id == m.StudentGuardianRelationship.student_id)
        .where(m.StudentGuardianRelationship.guardian_id == guardian_id)
    ).all()
    return [
        {"student_id": str(s.id), "child_id": s.child_id, "name": f"{s.legal_first_name} {s.legal_surname}",
         "relationship_type": r.relationship_type, "active": r.valid_to is None}
        for r, s in rows
    ]

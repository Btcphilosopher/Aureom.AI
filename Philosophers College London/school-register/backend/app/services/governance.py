"""Data-protection governance: retention schedule, data subject requests, subject access export, access review."""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import attendance as att
from app.services import audit
from app.services.academic import academic_record
from app.services.common import bad_request, next_reference
from app.services.journey import build_journey

# Illustrative defaults reflecting common UK school practice. Institutions MUST review these
# against current statutory guidance and their own records management policy.
DEFAULT_RETENTION = [
    ("CHILD_ID", "Permanent Child ID and minimal identity index", "N/A", None, "RETAIN",
     "Needed to prevent re-issue and to link the longitudinal record; minimal fields only."),
    ("PUPIL_EDUCATIONAL_RECORD", "Core educational record (enrolments, placements, results)", "DATE_OF_BIRTH", 25,
     "REVIEW", "Commonly retained until the pupil's 25th birthday by the last school attended."),
    ("ATTENDANCE_DETAIL", "Session-level attendance marks", "ACADEMIC_YEAR_END", 3, "ANONYMISE",
     "Detail kept for the current year plus a period; aggregates retained in the educational record."),
    ("ADMISSION_UNSUCCESSFUL", "Unsuccessful admission applications", "DECISION_DATE", 1, "DELETE",
     "Retained for the appeal period then deleted."),
    ("SUPPORT_RECORDS", "Educational support records and plans", "DATE_OF_BIRTH", 25, "REVIEW",
     "Reviewed with the educational record; may be longer where statutory plans apply."),
    ("SAFEGUARDING_ADMIN", "Safeguarding-administrative records", "DATE_OF_BIRTH", 25, "REVIEW",
     "Follow current statutory safeguarding guidance; never destroyed while an enquiry is open."),
    ("GUARDIAN_CONTACTS", "Ended parent/guardian contact details", "RELATIONSHIP_END", 6, "REVIEW", None),
    ("TRANSFER_PACKAGES", "Generated transfer packages", "TRANSFER_DATE", 1, "DELETE",
     "Delivered packages need not be kept once receipt is confirmed."),
    ("AUDIT_LOG", "Audit trail", "EVENT_DATE", 7, "REVIEW", "Supports accountability and breach investigation."),
    ("ALUMNI_CONTACT", "Alumni contact details (consent-based)", "CONSENT_WITHDRAWN", 0, "DELETE",
     "Deleted on withdrawal of consent."),
]


def ensure_retention_defaults(db: Session) -> None:
    if db.scalar(select(func.count()).select_from(m.RetentionPolicy)):
        return
    for code, desc, trigger, years, action, basis in DEFAULT_RETENTION:
        db.add(m.RetentionPolicy(record_type=code, description=desc, trigger_event=trigger, retention_years=years,
                                 action=action, legal_basis=basis))
    db.flush()


def retention_review(db: Session, scope: set[uuid.UUID] | None) -> list[dict[str, Any]]:
    """Records past their review point. Nothing is deleted automatically — an authorised person decides."""
    today = date.today()
    out = []
    cutoff_dob = date(today.year - 25, today.month, min(today.day, 28))
    q = select(m.Student).where(m.Student.date_of_birth <= cutoff_dob, m.Student.status.in_(["LEFT", "ALUMNI"]))
    if scope is not None:
        q = q.where(m.Student.id.in_(select(m.Enrolment.student_id).where(m.Enrolment.institution_id.in_(scope or {None}))))
    for s in db.scalars(q.limit(200)):
        out.append({"record_type": "PUPIL_EDUCATIONAL_RECORD", "student_id": str(s.id), "child_id": s.child_id,
                    "reason": "Pupil is over 25 and no longer on roll", "action": "REVIEW"})
    old_adm = db.scalars(select(m.Admission).where(
        m.Admission.status.in_(["REJECTED", "WITHDRAWN"]), m.Admission.decided_at < datetime.now(UTC) - timedelta(days=365)
    ).limit(200))
    for a in old_adm:
        out.append({"record_type": "ADMISSION_UNSUCCESSFUL", "admission_id": str(a.id),
                    "reference": a.application_number, "reason": "Decided more than 12 months ago", "action": "DELETE"})
    for d in db.scalars(select(m.StudentDocument).where(
        m.StudentDocument.retain_until < today, m.StudentDocument.deleted_at.is_(None)).limit(200)):
        out.append({"record_type": "DOCUMENT", "document_id": str(d.id), "reference": d.title,
                    "reason": f"Retention date {d.retain_until} has passed", "action": "REVIEW"})
    return out


def create_dsr(db: Session, principal, data: dict[str, Any]) -> m.DataSubjectRequest:
    received = data.get("received_on") or date.today()
    dsr = m.DataSubjectRequest(
        reference=next_reference(db, "dsr_ref_seq", "DSR"), student_id=data.get("student_id"),
        institution_id=data.get("institution_id"), request_type=data["request_type"],
        requester_name=data["requester_name"], requester_relationship=data["requester_relationship"],
        received_on=received, due_on=received + timedelta(days=30), description=data.get("description"),
        status="RECEIVED", handled_by_id=principal.id,
    )
    db.add(dsr)
    db.flush()
    audit.record(db, principal, "dsr.create", "data_subject_request", dsr.id, student_id=dsr.student_id,
                 details={"type": dsr.request_type})
    return dsr


def update_dsr(db: Session, principal, dsr: m.DataSubjectRequest, data: dict[str, Any]) -> None:
    for k in ["status", "identity_verified", "outcome", "due_on"]:
        if k in data and data[k] is not None:
            setattr(dsr, k, data[k])
    if dsr.status in {"COMPLETED", "REFUSED"} and not dsr.closed_at:
        if not dsr.outcome:
            raise bad_request("Record the outcome before closing a request")
        dsr.closed_at = datetime.now(UTC)
    audit.record(db, principal, "dsr.update", "data_subject_request", dsr.id, student_id=dsr.student_id,
                 details={k: str(v) for k, v in data.items()})


def subject_access_export(db: Session, principal, student: m.Student, dsr: m.DataSubjectRequest | None) -> dict[str, Any]:
    """Everything held about a child, for a verified access request. Sensitive notes are included for review
    by the DPO, who must redact third-party information before disclosure."""
    j = build_journey(db, student, None)
    rels = db.scalars(select(m.StudentGuardianRelationship).where(m.StudentGuardianRelationship.student_id == student.id))
    support = db.scalars(select(m.EducationalSupportRecord).where(m.EducationalSupportRecord.student_id == student.id))
    history = db.scalars(select(m.StudentIdentityHistory).where(m.StudentIdentityHistory.student_id == student.id))
    docs = db.scalars(select(m.StudentDocument).where(m.StudentDocument.student_id == student.id))
    consents = db.scalars(select(m.ConsentRecord).where(m.ConsentRecord.student_id == student.id))
    out = {
        "generated_at": datetime.now(UTC).isoformat(),
        "request_reference": dsr.reference if dsr else None,
        "notice": "Review and redact third-party data before disclosure (UK GDPR Art. 15(4)).",
        "identity": {c: (getattr(student, c).isoformat() if isinstance(getattr(student, c), date) else getattr(student, c))
                     for c in ["child_id", "legal_first_name", "middle_names", "legal_surname", "preferred_name",
                               "date_of_birth", "preferred_language", "address_line1", "town", "postcode",
                               "original_registration_date", "status"]},
        "identity_history": [{"field": h.field_name, "old": h.old_value, "new": h.new_value, "type": h.change_type,
                              "reason": h.reason, "at": h.changed_at.isoformat()} for h in history],
        "journey": j,
        "attendance": att.student_history(db, student.id, None, limit=0),
        "academic": academic_record(db, student.id, None),
        "contacts": [{"name": f"{r.guardian.first_name} {r.guardian.surname}", "relationship": r.relationship_type,
                      "from": r.valid_from.isoformat(), "to": r.valid_to.isoformat() if r.valid_to else None}
                     for r in rels],
        "support_records": [{"category": s.category, "title": s.title, "details": s.details, "sensitivity": s.sensitivity,
                             "start": s.start_date.isoformat(), "status": s.status} for s in support],
        "documents": [{"title": d.title, "category": d.category, "uploaded_at": d.uploaded_at.isoformat(),
                       "deleted": bool(d.deleted_at)} for d in docs],
        "consents": [{"type": c.consent_type, "granted": c.granted, "from": c.effective_from.isoformat(),
                      "withdrawn": c.withdrawn_at.isoformat() if c.withdrawn_at else None} for c in consents],
    }
    audit.record(db, principal, "dsr.subject_access_export", "student", student.id, student_id=student.id,
                 purpose=f"Subject access request {dsr.reference}" if dsr else "Subject access request",
                 details={"dsr": dsr.reference if dsr else None})
    return out


def access_review(db: Session) -> list[dict[str, Any]]:
    users = db.scalars(select(m.User).order_by(m.User.full_name)).all()
    now = datetime.now(UTC)
    out = []
    for u in users:
        sensitive = sorted({p.code for a in u.role_assignments for p in a.role.permissions if p.is_sensitive})
        out.append({
            "user_id": str(u.id), "name": u.full_name, "email": u.email, "active": u.is_active,
            "mfa_enabled": u.mfa_enabled,
            "roles": [{"role": a.role.code, "scope": a.scope_type,
                       "target": a.institution.name if a.institution else (a.group.name if a.group else "All")}
                      for a in u.role_assignments],
            "sensitive_permissions": sensitive,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "dormant": bool(u.last_login_at is None or (now - u.last_login_at).days > 90),
            "last_access_review_at": u.last_access_review_at.isoformat() if u.last_access_review_at else None,
            "review_due": u.last_access_review_at is None or (now - u.last_access_review_at).days > 180,
        })
    return out

from __future__ import annotations

import io
import uuid
from datetime import date

import segno
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.core.db import get_db
from app.schemas import ConsentIn, DirectRegistrationIn, IdentityUpdateIn, PlacementChangeIn
from app.security.access import Principal, ensure_student_access, visible_record_institutions
from app.services import academic, audit, documents, identity, journey, register, students
from app.services import attendance as att
from app.services import guardians as guardian_service
from app.services import transfers as transfer_service
from app.services.child_id import normalise_child_id
from app.services.common import age_on, get_or_404
from app.services.pdf import transcript_pdf

router = APIRouter(prefix="/students", tags=["Students & Child ID"])


def load_student(db: Session, principal: Principal, student_id, perm: str = "student.read") -> m.Student:
    s = get_or_404(db, m.Student, student_id, "Student")
    if s.status == "MERGED":
        s = db.get(m.Student, s.merged_into_id)
    ensure_student_access(db, principal, s, perm)
    return s


@router.get("/search")
def search(q: str | None = None, date_of_birth: date | None = None, institution_id: uuid.UUID | None = None,
           year_group_id: uuid.UUID | None = None, class_id: uuid.UUID | None = None, include_former: bool = True,
           limit: int = Query(50, le=200), principal: Principal = Depends(require("student.read")),
           db: Session = Depends(get_db)):
    """Central child lookup by Child ID, name, previous name, date of birth, admission number, school, year or class."""
    results = register.search_students(
        db, principal.institutions_for("student.read"), q=q, date_of_birth=date_of_birth,
        institution_id=institution_id, year_group_id=year_group_id, class_id=class_id,
        include_former=include_former, limit=limit)
    audit.record(db, principal, "student.search", "student", None,
                 details={"q": (q or "")[:60], "dob": str(date_of_birth) if date_of_birth else None,
                          "results": len(results)})
    db.commit()
    return results


@router.get("/lookup/{child_id}")
def lookup(child_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    """Direct Child ID resolution (also resolves IDs retired by an identity merge)."""
    cid = normalise_child_id(child_id) or child_id.strip().upper()
    s = db.scalar(select(m.Student).where(m.Student.child_id == cid))
    redirected_from = None
    if s is None:
        sid = db.scalar(select(m.StudentIdentifier.student_id).where(m.StudentIdentifier.value == cid))
        s = db.get(m.Student, sid) if sid else None
    if s is not None and s.status == "MERGED":
        redirected_from = s.child_id
        s = db.get(m.Student, s.merged_into_id)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No record for that Child ID")
    ensure_student_access(db, principal, s)
    return {"student_id": str(s.id), "child_id": s.child_id, "redirected_from": redirected_from}


@router.post("", status_code=201)
def register_child(body: DirectRegistrationIn, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_db)):
    """Directly register a child (e.g. data migration). Normal intake should use Admissions."""
    principal.require("student.create", body.institution_id)
    principal.require("enrolment.manage", body.institution_id)
    candidates = identity.find_candidates(db, body.legal_first_name, body.legal_surname, body.date_of_birth, body.postcode)
    if candidates and not body.confirm_no_duplicate:
        raise HTTPException(status.HTTP_409_CONFLICT, {
            "message": "Possible existing record(s) found. A second Child ID will not be created automatically.",
            "candidates": candidates})
    if candidates and not body.reconciliation_note:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Record why the candidates are not the same child")
    inst = get_or_404(db, m.Institution, body.institution_id, "Institution")
    year = get_or_404(db, m.AcademicYear, body.academic_year_id, "Academic year")
    yg = get_or_404(db, m.YearGroup, body.year_group_id, "Year group")
    cls = get_or_404(db, m.SchoolClass, body.class_id, "Class") if body.class_id else None
    data = body.model_dump(include=set(students.IDENTITY_FIELDS))
    s = students.create_student(db, principal, inst, data, registration_date=body.start_date)
    students.enrol(db, principal, s, inst, body.start_date, year, yg, cls, entry_route="MIGRATION",
                   placement_reason="MIGRATION")
    if candidates:
        audit.record(db, principal, "identity.duplicate_override", "student", s.id, student_id=s.id,
                     details={"candidates": [c["child_id"] for c in candidates], "note": body.reconciliation_note})
    db.commit()
    return {"student_id": str(s.id), "child_id": s.child_id}


@router.get("/{student_id}")
def profile(student_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    """Student overview: identity, registration and administrative summary."""
    s = load_student(db, principal, student_id)
    placements = register.current_placements(db, [s.id]).get(s.id, {})
    enrolments = db.scalars(select(m.Enrolment).where(m.Enrolment.student_id == s.id).order_by(m.Enrolment.start_date)).all()
    leaving = db.scalars(select(m.LeavingRecord).where(m.LeavingRecord.student_id == s.id)
                         .order_by(m.LeavingRecord.leaving_date.desc())).first()
    guardian_count = db.scalar(select(func.count()).select_from(m.StudentGuardianRelationship).where(
        m.StudentGuardianRelationship.student_id == s.id, m.StudentGuardianRelationship.valid_to.is_(None)))
    consents = {c.consent_type: c.granted for c in db.scalars(
        select(m.ConsentRecord).where(m.ConsentRecord.student_id == s.id, m.ConsentRecord.withdrawn_at.is_(None))
        .order_by(m.ConsentRecord.effective_from))}
    sup_scope = principal.institutions_for("support.read")
    support_flag = None
    if principal.has("support.read"):
        q = select(func.count()).select_from(m.EducationalSupportRecord).where(
            m.EducationalSupportRecord.student_id == s.id, m.EducationalSupportRecord.status == "ACTIVE",
            m.EducationalSupportRecord.sensitivity == "SUPPORT")
        if sup_scope is not None:
            q = q.where(m.EducationalSupportRecord.institution_id.in_(sup_scope or {uuid.uuid4()}))
        support_flag = db.scalar(q)
    att_scope = visible_record_institutions(db, principal, s.id, "attendance.read", "ATTENDANCE")
    year_id = placements.get("academic_year_id")
    att_current = att.summary(db, m.AttendanceRecord.student_id == s.id,
                              m.AttendanceRecord.academic_year_id == uuid.UUID(year_id)) if year_id and (
        att_scope is None or uuid.UUID(placements["institution_id"]) in att_scope) else None
    audit.record(db, principal, "student.view", "student", s.id, student_id=s.id)
    db.commit()
    insts = {i.id: i.name for i in db.scalars(select(m.Institution))}
    return {
        "student_id": str(s.id), "child_id": s.child_id, "is_demo": s.is_demo,
        "identity": {
            "legal_first_name": s.legal_first_name, "middle_names": s.middle_names, "legal_surname": s.legal_surname,
            "preferred_name": s.preferred_name, "date_of_birth": s.date_of_birth.isoformat(),
            "age": age_on(s.date_of_birth), "preferred_language": s.preferred_language,
            "previous_names": students.previous_names(db, s.id),
            "address_line1": s.address_line1, "address_line2": s.address_line2, "town": s.town,
            "postcode": s.postcode, "country": s.country,
            "has_photo": s.photo_document_id is not None and consents.get("PHOTOGRAPH_ADMIN") is True,
        },
        "registration": {
            "original_registration_date": s.original_registration_date.isoformat(), "status": s.status,
            "current_school": placements.get("school") if placements.get("enrolment_status") == "ACTIVE" else None,
            "current_institution_id": placements.get("institution_id") if placements.get("enrolment_status") == "ACTIVE" else None,
            "current_academic_year": placements.get("academic_year"),
            "current_year_group": placements.get("year_group"), "current_class": placements.get("class_name"),
            "current_class_id": placements.get("class_id"), "current_year_group_id": placements.get("year_group_id"),
            "current_enrolment_id": placements.get("enrolment_id") if placements.get("enrolment_status") == "ACTIVE" else None,
            "admission_number": placements.get("admission_number"),
            "last_school": placements.get("school"),
            "previous_schools": sorted({insts[e.institution_id] for e in enrolments if e.status != "ACTIVE"}),
            "enrolment_count": len(enrolments),
            "leaving_date": leaving.leaving_date.isoformat() if leaving and s.status != "ACTIVE" else None,
            "leaving_reason": leaving.leaving_reason if leaving and s.status != "ACTIVE" else None,
        },
        "administrative": {
            "active_guardian_links": guardian_count, "consents": consents,
            "active_support_arrangements": support_flag,
        },
        "attendance_current_year": att_current,
    }


@router.patch("/{student_id}/identity")
def update_identity(student_id: str, body: IdentityUpdateIn, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "student.update_identity")
    changes = dict(body.changes)
    if "date_of_birth" in changes and isinstance(changes["date_of_birth"], str):
        changes["date_of_birth"] = date.fromisoformat(changes["date_of_birth"])
    for k in ("legal_first_name", "legal_surname"):
        if k in changes and not changes[k]:
            raise HTTPException(400, f"{k} cannot be empty")
    changed = students.update_identity(db, principal, s, changes, body.reason, body.change_type, body.evidence)
    db.commit()
    return {"changed": changed, "child_id": s.child_id}


@router.get("/{student_id}/identity-history")
def identity_history(student_id: str, principal: Principal = Depends(require("student.read")),
                     db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    users = {u.id: u.full_name for u in db.scalars(select(m.User))}
    rows = db.scalars(select(m.StudentIdentityHistory).where(m.StudentIdentityHistory.student_id == s.id)
                      .order_by(m.StudentIdentityHistory.changed_at.desc()))
    identifiers = db.scalars(select(m.StudentIdentifier).where(m.StudentIdentifier.student_id == s.id)
                             .order_by(m.StudentIdentifier.issued_at))
    return {
        "history": [{"id": str(r.id), "field": r.field_name, "old_value": r.old_value, "new_value": r.new_value,
                     "change_type": r.change_type, "reason": r.reason, "evidence": r.evidence,
                     "changed_by": users.get(r.changed_by_id), "changed_at": r.changed_at.isoformat()} for r in rows],
        "identifiers": [{"type": i.identifier_type, "value": i.value, "active": i.is_active, "note": i.note,
                         "issued_at": i.issued_at.isoformat()} for i in identifiers],
    }


@router.get("/{student_id}/journey")
def get_journey(student_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    """The chronological educational journey (one row per academic-year placement)."""
    s = load_student(db, principal, student_id)
    detail = visible_record_institutions(db, principal, s.id, "attendance.read", "ENROLMENT_HISTORY")
    return journey.build_journey(db, s, detail)


@router.get("/{student_id}/enrolments")
def get_enrolments(student_id: str, principal: Principal = Depends(require("student.read")),
                   db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    rows = db.scalars(select(m.Enrolment).where(m.Enrolment.student_id == s.id).order_by(m.Enrolment.start_date))
    return [{"id": str(e.id), "institution_id": str(e.institution_id), "school": e.institution.name,
             "admission_number": e.admission_number, "type": e.enrolment_type, "entry_route": e.entry_route,
             "start_date": e.start_date.isoformat(), "end_date": e.end_date.isoformat() if e.end_date else None,
             "status": e.status} for e in rows]


@router.post("/{student_id}/placement")
def change_placement(student_id: str, body: PlacementChangeIn, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_db)):
    """Change class or year group within the current academic year (history preserved)."""
    s = load_student(db, principal, student_id)
    enrolment = students.active_main_enrolment(db, s.id)
    if enrolment is None:
        raise HTTPException(409, "No active enrolment")
    principal.require("enrolment.manage", enrolment.institution_id)
    yg = get_or_404(db, m.YearGroup, body.year_group_id, "Year group")
    cls = get_or_404(db, m.SchoolClass, body.class_id, "Class") if body.class_id else None
    mem = students.change_placement(db, principal, enrolment, body.effective_date, yg, cls, body.reason)
    db.commit()
    return {"membership_id": str(mem.id)}


@router.get("/{student_id}/attendance")
def get_attendance(student_id: str, academic_year_id: uuid.UUID | None = None,
                   principal: Principal = Depends(require("attendance.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "attendance.read")
    scope = visible_record_institutions(db, principal, s.id, "attendance.read", "ATTENDANCE")
    return att.student_history(db, s.id, scope, academic_year_id)


@router.get("/{student_id}/academic")
def get_academic(student_id: str, principal: Principal = Depends(require("academic.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "academic.read")
    scope = visible_record_institutions(db, principal, s.id, "academic.read", "ACADEMIC")
    rec = academic.academic_record(db, s.id, scope)
    rep_scope = visible_record_institutions(db, principal, s.id, "academic.read", "REPORTS")
    if rep_scope is not None:
        rec["reports"] = [r for r in academic.academic_record(db, s.id, rep_scope)["reports"]]
    return rec


@router.get("/{student_id}/transcript.pdf")
def transcript(student_id: str, principal: Principal = Depends(require("reports.publish")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "academic.read")
    scope = visible_record_institutions(db, principal, s.id, "academic.read", "ACADEMIC")
    j = journey.build_journey(db, s, scope)
    rec = academic.academic_record(db, s.id, scope)
    pdf = transcript_pdf(academic.transcript_data(db, s, j, rec))
    audit.record(db, principal, "academic.transcript_generated", "student", s.id, student_id=s.id)
    db.commit()
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="transcript-{s.child_id}.pdf"', "Cache-Control": "no-store"})


@router.get("/{student_id}/guardians")
def get_guardians(student_id: str, include_ended: bool = True, principal: Principal = Depends(require("guardian.read")),
                  db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "guardian.read")
    sensitive = principal.has("guardian.read_sensitive") and (
        principal.institutions_for("guardian.read_sensitive") is None
        or bool(set(db.scalars(select(m.Enrolment.institution_id).where(m.Enrolment.student_id == s.id)))
                & principal.institutions_for("guardian.read_sensitive")))
    q = select(m.StudentGuardianRelationship).where(m.StudentGuardianRelationship.student_id == s.id)
    if not include_ended:
        q = q.where(m.StudentGuardianRelationship.valid_to.is_(None))
    rels = db.scalars(q.order_by(m.StudentGuardianRelationship.valid_to.is_not(None),
                                 m.StudentGuardianRelationship.contact_priority)).all()
    if sensitive:
        audit.record(db, principal, "guardian.sensitive_view", "student", s.id, student_id=s.id)
        db.commit()
    return {"can_view_sensitive": sensitive,
            "relationships": [guardian_service.serialize_relationship(r, sensitive) for r in rels]}


@router.get("/{student_id}/transfers")
def get_transfers(student_id: str, principal: Principal = Depends(require("transfer.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "transfer.read")
    rows = db.scalars(select(m.SchoolTransfer).where(m.SchoolTransfer.student_id == s.id)
                      .order_by(m.SchoolTransfer.effective_date.desc()))
    return [transfer_service.serialize(db, t) for t in rows]


@router.get("/{student_id}/audit")
def get_audit(student_id: str, principal: Principal = Depends(require("audit.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    rows = db.scalars(select(m.AuditLog).where(m.AuditLog.student_id == s.id).order_by(m.AuditLog.id.desc()).limit(300))
    return [{"id": r.id, "occurred_at": r.occurred_at.isoformat(), "actor_type": r.actor_type, "user": r.user_email,
             "action": r.action, "entity_type": r.entity_type, "details": r.details, "purpose": r.purpose}
            for r in rows]


@router.get("/{student_id}/consents")
def get_consents(student_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    rows = db.scalars(select(m.ConsentRecord).where(m.ConsentRecord.student_id == s.id)
                      .order_by(m.ConsentRecord.effective_from.desc()))
    return [{"id": str(c.id), "consent_type": c.consent_type, "granted": c.granted,
             "effective_from": c.effective_from.isoformat(), "expires_on": c.expires_on.isoformat() if c.expires_on else None,
             "withdrawn_at": c.withdrawn_at.isoformat() if c.withdrawn_at else None, "note": c.note} for c in rows]


@router.post("/{student_id}/consents", status_code=201)
def add_consent(student_id: str, body: ConsentIn, principal: Principal = Depends(require("guardian.manage")),
                db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id, "guardian.manage")
    from datetime import UTC, datetime

    for prior in db.scalars(select(m.ConsentRecord).where(
        m.ConsentRecord.student_id == s.id, m.ConsentRecord.consent_type == body.consent_type,
        m.ConsentRecord.withdrawn_at.is_(None))):
        prior.withdrawn_at = datetime.now(UTC)
    c = m.ConsentRecord(student_id=s.id, recorded_by_id=principal.id,
                        effective_from=body.effective_from or date.today(),
                        **body.model_dump(exclude={"effective_from"}))
    db.add(c)
    db.flush()
    audit.record(db, principal, "consent.record", "consent_record", c.id, student_id=s.id,
                 details={"type": body.consent_type, "granted": body.granted})
    db.commit()
    return {"id": str(c.id)}


@router.get("/{student_id}/qr.svg")
def child_id_qr(student_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    """QR code for authorised administrative use. Encodes only the Child ID — no personal data."""
    s = load_student(db, principal, student_id)
    buf = io.BytesIO()
    # A standalone SVG document (with xmlns) so it renders as an <img> as well as inline.
    segno.make(s.child_id, error="m").save(buf, kind="svg", scale=5, dark="#14213d", xmldecl=False, svgclass=None)
    svg = buf.getvalue()
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.post("/{student_id}/photo", status_code=201)
def upload_photo(student_id: str, file: UploadFile = File(...), principal: Principal = Depends(get_principal),
                 db: Session = Depends(get_db), title: str = Form("Profile photograph")):
    s = load_student(db, principal, student_id, "student.update_identity")
    consent = db.scalar(select(m.ConsentRecord).where(
        m.ConsentRecord.student_id == s.id, m.ConsentRecord.consent_type == "PHOTOGRAPH_ADMIN",
        m.ConsentRecord.withdrawn_at.is_(None)).order_by(m.ConsentRecord.effective_from.desc()))
    if consent is None or not consent.granted:
        raise HTTPException(409, "Photograph consent (administrative use) has not been recorded as granted")
    if file.content_type not in {"image/png", "image/jpeg", "image/webp"}:
        raise HTTPException(400, "Photo must be PNG, JPEG or WebP")
    enrolment = students.active_main_enrolment(db, s.id)
    doc = documents.store(db, principal, file.file.read(), filename=file.filename or "photo", content_type=file.content_type,
                          category="PHOTO", title=title, student_id=s.id,
                          institution_id=enrolment.institution_id if enrolment else None)
    s.photo_document_id = doc.id
    db.commit()
    return {"document_id": str(doc.id)}


@router.get("/{student_id}/photo")
def get_photo(student_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    if not s.photo_document_id:
        raise HTTPException(404, "No photograph")
    doc = db.get(m.StudentDocument, s.photo_document_id)
    data = documents.read(db, principal, doc, purpose="Profile photograph display")
    db.commit()
    return Response(data, media_type=doc.content_type, headers={"Cache-Control": "private, no-store"})

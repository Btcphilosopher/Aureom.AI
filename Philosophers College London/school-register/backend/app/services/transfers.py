"""School transfers with permanent Child ID continuity.

Workflow: DRAFT -> REQUESTED (sending school) -> UNDER_REVIEW -> APPROVED (receiving
school) -> COMPLETED (new enrolment opened, previous closed). Outside the network the
receiving step is replaced by generating a secure, purpose-limited transfer package.
Only the record categories selected at initiation are shared, and every step is logged.
"""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.services import attendance as att
from app.services import audit, documents, leaving
from app.services.common import bad_request, conflict, next_reference
from app.services.students import active_main_enrolment, close_enrolment, enrol

INTERNAL_TYPES = {"WITHIN_NETWORK", "BETWEEN_GROUPS", "TEMPORARY_PLACEMENT", "INTO_NETWORK"}
EXTERNAL_TYPES = {"OUT_OF_NETWORK", "INTERNATIONAL"}


def initiate(db: Session, principal, student: m.Student, data: dict[str, Any]) -> m.SchoolTransfer:
    ttype = data["transfer_type"]
    cats = data.get("record_categories") or ["IDENTITY", "ENROLMENT_HISTORY"]
    if not set(cats) <= set(m.TRANSFER_CATEGORIES):
        raise bad_request("Unknown record category")
    if "IDENTITY" not in cats:
        cats = ["IDENTITY", *cats]
    if not data.get("purpose"):
        raise bad_request("A purpose is required for any transfer of records")
    from_enrolment = None
    from_inst_id = None
    if ttype == "INTO_NETWORK":
        if active_main_enrolment(db, student.id):
            raise conflict("Child already has an active enrolment in the network")
        if not data.get("external_institution_name"):
            raise bad_request("Name of the previous (external) school is required")
    else:
        from_enrolment = active_main_enrolment(db, student.id)
        if from_enrolment is None:
            raise conflict("Child has no active enrolment to transfer from")
        from_inst_id = from_enrolment.institution_id
        principal.require("transfer.initiate", from_inst_id)
    to_inst_id = data.get("to_institution_id")
    if ttype in INTERNAL_TYPES:
        if not to_inst_id:
            raise bad_request("A receiving participating school is required")
        to_inst = db.get(m.Institution, to_inst_id)
        if to_inst is None or not to_inst.participating:
            raise bad_request("Receiving school is not a participating institution")
        if to_inst_id == from_inst_id:
            raise bad_request("Receiving school must differ from the current school")
        if ttype == "INTO_NETWORK":
            principal.require("transfer.initiate", to_inst_id)
    else:
        to_inst_id = None
        if not data.get("external_institution_name"):
            raise bad_request("Destination school name is required for transfers outside the network")
    effective = data["effective_date"]
    if from_enrolment and effective < from_enrolment.start_date:
        raise bad_request("Effective date precedes the current enrolment")
    t = m.SchoolTransfer(
        transfer_number=next_reference(db, "transfer_ref_seq", "TRF"),
        student_id=student.id, transfer_type=ttype,
        from_institution_id=from_inst_id, from_enrolment_id=from_enrolment.id if from_enrolment else None,
        to_institution_id=to_inst_id,
        external_institution_name=data.get("external_institution_name"),
        external_institution_country=data.get("external_institution_country"),
        external_contact=data.get("external_contact"),
        proposed_year_group_id=data.get("proposed_year_group_id"), proposed_class_id=data.get("proposed_class_id"),
        effective_date=effective, end_date=data.get("end_date"), status="DRAFT", reason=data.get("reason"),
        purpose=data["purpose"], record_categories=cats, requested_by_id=principal.id,
    )
    db.add(t)
    db.flush()
    audit.record(db, principal, "transfer.initiate", "school_transfer", t.id, student_id=student.id,
                 institution_id=from_inst_id or to_inst_id,
                 details={"type": ttype, "to": str(to_inst_id) if to_inst_id else t.external_institution_name,
                          "categories": cats})
    return t


def submit(db: Session, principal, t: m.SchoolTransfer) -> None:
    if t.status != "DRAFT":
        raise conflict("Only draft transfers can be submitted")
    t.status = "REQUESTED"
    t.requested_at = datetime.now(UTC)
    audit.record(db, principal, "transfer.submit", "school_transfer", t.id, student_id=t.student_id,
                 institution_id=t.from_institution_id)


def review(db: Session, principal, t: m.SchoolTransfer, decision: str, note: str | None,
           year_group_id: uuid.UUID | None, class_id: uuid.UUID | None) -> None:
    if t.transfer_type in EXTERNAL_TYPES:
        raise bad_request("Transfers outside the network are completed by generating a transfer package")
    if t.status not in {"REQUESTED", "UNDER_REVIEW"}:
        raise conflict("Transfer is not awaiting review")
    principal.require("transfer.approve", t.to_institution_id)
    if decision == "START_REVIEW":
        t.status = "UNDER_REVIEW"
    elif decision == "APPROVE":
        yg_id = year_group_id or t.proposed_year_group_id
        if not yg_id:
            raise bad_request("The receiving school must confirm a year group")
        yg = db.get(m.YearGroup, yg_id)
        if yg is None or yg.institution_id != t.to_institution_id:
            raise bad_request("Year group does not belong to the receiving school")
        if class_id:
            c = db.get(m.SchoolClass, class_id)
            if c is None or c.institution_id != t.to_institution_id or c.year_group_id != yg.id:
                raise bad_request("Class does not match the receiving year group")
        t.proposed_year_group_id = yg.id
        t.proposed_class_id = class_id or t.proposed_class_id
        t.status = "APPROVED"
    elif decision == "REJECT":
        if not note:
            raise bad_request("A reason is required to reject a transfer")
        t.status = "REJECTED"
    else:
        raise bad_request("decision must be START_REVIEW, APPROVE or REJECT")
    t.reviewed_by_id = principal.id
    t.reviewed_at = datetime.now(UTC)
    t.decision_note = note
    audit.record(db, principal, f"transfer.{decision.lower()}", "school_transfer", t.id, student_id=t.student_id,
                 institution_id=t.to_institution_id, details={"note": note})


def cancel(db: Session, principal, t: m.SchoolTransfer, note: str) -> None:
    if t.status in {"COMPLETED", "REJECTED", "CANCELLED"}:
        raise conflict("Transfer can no longer be cancelled")
    t.status = "CANCELLED"
    t.decision_note = note
    audit.record(db, principal, "transfer.cancel", "school_transfer", t.id, student_id=t.student_id,
                 institution_id=t.from_institution_id or t.to_institution_id, details={"note": note})


def complete(db: Session, principal, t: m.SchoolTransfer) -> m.SchoolTransfer:
    student = db.get(m.Student, t.student_id)
    if t.transfer_type in EXTERNAL_TYPES:
        if t.status not in {"REQUESTED", "UNDER_REVIEW", "APPROVED"}:
            raise conflict("Transfer must be submitted before completion")
        principal.require("transfer.initiate", t.from_institution_id)
        doc = build_package(db, principal, t)
        t.package_document_id = doc.id
        t.package_sha256 = doc.sha256
        reason = "MOVED_ABROAD" if t.transfer_type == "INTERNATIONAL" else "TRANSFERRED"
        enrolment = db.get(m.Enrolment, t.from_enrolment_id)
        leaving.record_leaving(db, principal, enrolment, t.effective_date, reason,
                               destination_name=t.external_institution_name,
                               destination_country=t.external_institution_country, transfer_id=t.id)
    else:
        if t.status != "APPROVED":
            raise conflict("Transfer must be approved by the receiving school first")
        principal.require("transfer.approve", t.to_institution_id)
        to_inst = db.get(m.Institution, t.to_institution_id)
        year = db.scalar(select(m.AcademicYear).where(
            m.AcademicYear.institution_id == to_inst.id, m.AcademicYear.start_date <= t.effective_date,
            m.AcademicYear.end_date >= t.effective_date,
        ))
        if year is None:
            raise conflict("Receiving school has no academic year covering the effective date")
        yg = db.get(m.YearGroup, t.proposed_year_group_id)
        cls = db.get(m.SchoolClass, t.proposed_class_id) if t.proposed_class_id else None
        if cls and cls.academic_year_id != year.id:
            cls = None
        if t.transfer_type == "TEMPORARY_PLACEMENT":
            new = enrol(db, principal, student, to_inst, t.effective_date, year, yg, cls, entry_route="TRANSFER_IN",
                        enrolment_type="TEMPORARY", transfer_in_id=t.id, placement_reason="TRANSFER_IN")
        else:
            if t.from_enrolment_id:
                prev = db.get(m.Enrolment, t.from_enrolment_id)
                if prev.status == "ACTIVE":
                    dest = to_inst
                    # Last day at the sending school is the day before the child starts at the receiving school.
                    last_day = max(prev.start_date, t.effective_date - timedelta(days=1))
                    leaving.record_leaving(db, principal, prev, last_day, "TRANSFERRED",
                                           destination_institution_id=dest.id, destination_name=dest.name,
                                           transfer_id=t.id)
            new = enrol(db, principal, student, to_inst, t.effective_date, year, yg, cls, entry_route="TRANSFER_IN",
                        transfer_in_id=t.id, placement_reason="TRANSFER_IN")
        t.to_enrolment_id = new.id
    t.status = "COMPLETED"
    t.completed_at = datetime.now(UTC)
    db.flush()
    audit.record(db, principal, "transfer.complete", "school_transfer", t.id, student_id=t.student_id,
                 institution_id=t.to_institution_id or t.from_institution_id,
                 details={"child_id": student.child_id, "child_id_unchanged": True,
                          "categories_shared": t.record_categories})
    return t


def end_temporary_placement(db: Session, principal, t: m.SchoolTransfer, end: date) -> None:
    if t.transfer_type != "TEMPORARY_PLACEMENT" or t.status != "COMPLETED" or not t.to_enrolment_id:
        raise bad_request("Not an active temporary placement")
    enrolment = db.get(m.Enrolment, t.to_enrolment_id)
    principal.require("transfer.approve", enrolment.institution_id)
    close_enrolment(db, enrolment, end, "COMPLETED", "COMPLETED")
    audit.record(db, principal, "transfer.temporary_ended", "school_transfer", t.id, student_id=t.student_id,
                 institution_id=enrolment.institution_id, details={"end": end.isoformat()})


# ---- transfer package ----------------------------------------------------------------------
def package_payload(db: Session, t: m.SchoolTransfer) -> dict[str, Any]:
    """Assemble ONLY the selected categories, and only records held by the sending school."""
    s = db.get(m.Student, t.student_id)
    src = t.from_institution_id
    cats = set(t.record_categories)
    payload: dict[str, Any] = {
        "package": {
            "transfer_number": t.transfer_number, "generated_at": datetime.now(UTC).isoformat(),
            "purpose": t.purpose, "categories": sorted(cats),
            "sending_school": db.get(m.Institution, src).name if src else None,
            "receiving_school": t.external_institution_name, "receiving_country": t.external_institution_country,
            "notice": "Confidential pupil information. Use only for the stated educational purpose. "
                      "Disclosed under UK GDPR / DPA 2018; do not onward-share without a lawful basis.",
        },
    }
    if "IDENTITY" in cats:
        payload["identity"] = {
            "child_id": s.child_id, "legal_first_name": s.legal_first_name, "middle_names": s.middle_names,
            "legal_surname": s.legal_surname, "preferred_name": s.preferred_name,
            "date_of_birth": s.date_of_birth.isoformat(), "preferred_language": s.preferred_language,
        }
    if "CONTACTS" in cats:
        rels = db.scalars(select(m.StudentGuardianRelationship).where(
            m.StudentGuardianRelationship.student_id == s.id, m.StudentGuardianRelationship.valid_to.is_(None)
        )).all()
        payload["contacts"] = [
            {"name": f"{r.guardian.first_name} {r.guardian.surname}", "relationship": r.relationship_type,
             "parental_responsibility": r.has_parental_responsibility, "phone": r.guardian.phone_primary,
             "email": r.guardian.email}
            for r in rels
        ]
    if "ENROLMENT_HISTORY" in cats:
        mems = db.scalars(select(m.ClassMembership).where(
            m.ClassMembership.student_id == s.id, m.ClassMembership.institution_id == src
        ).order_by(m.ClassMembership.start_date)).all()
        payload["enrolment_history"] = [
            {"academic_year": x.academic_year.label, "year_group": x.year_group.name,
             "class": x.school_class.name if x.school_class else None, "start": x.start_date.isoformat(),
             "end": x.end_date.isoformat() if x.end_date else None}
            for x in mems
        ]
    if "ATTENDANCE" in cats:
        payload["attendance"] = att.student_history(db, s.id, {src}, limit=0)["by_year"]
    if "ACADEMIC" in cats:
        payload["examinations"] = [
            {"qualification": e.qualification, "subject": e.subject_title, "grade": e.grade, "series": e.series}
            for e in db.scalars(select(m.ExaminationResult).where(
                m.ExaminationResult.student_id == s.id, m.ExaminationResult.institution_id == src))
        ]
        payload["assessments"] = [
            {"subject": a.subject.name, "title": a.title, "date": a.assessed_on.isoformat(), "grade": a.grade,
             "attainment": a.attainment}
            for a in db.scalars(select(m.AssessmentRecord).where(
                m.AssessmentRecord.student_id == s.id, m.AssessmentRecord.institution_id == src))
        ]
    if "REPORTS" in cats:
        payload["reports"] = [
            {"title": r.title, "type": r.report_type, "class_teacher_comment": r.class_teacher_comment,
             "headteacher_comment": r.headteacher_comment}
            for r in db.scalars(select(m.AcademicReport).where(
                m.AcademicReport.student_id == s.id, m.AcademicReport.institution_id == src,
                m.AcademicReport.status == "PUBLISHED"))
        ]
    if "SUPPORT" in cats:
        payload["support_arrangements"] = [
            {"category": r.category, "title": r.title, "start": r.start_date.isoformat(), "status": r.status}
            for r in db.scalars(select(m.EducationalSupportRecord).where(
                m.EducationalSupportRecord.student_id == s.id, m.EducationalSupportRecord.institution_id == src,
                m.EducationalSupportRecord.sensitivity == "SUPPORT"))
        ]
    return payload


def build_package(db: Session, principal, t: m.SchoolTransfer) -> m.StudentDocument:
    from app.services.pdf import transfer_package_pdf

    payload = package_payload(db, t)
    data_json = json.dumps(payload, indent=2, default=str).encode("utf-8")
    pdf_bytes = transfer_package_pdf(payload)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("transfer.json", data_json)
        zf.writestr("transfer-summary.pdf", pdf_bytes)
        zf.writestr("MANIFEST.txt", (
            f"Transfer {t.transfer_number}\nCategories: {', '.join(sorted(t.record_categories))}\n"
            f"transfer.json sha256={documents.sha256_hex(data_json)}\n"
            f"transfer-summary.pdf sha256={documents.sha256_hex(pdf_bytes)}\n"
        ))
    return documents.store(
        db, principal, buf.getvalue(), filename=f"{t.transfer_number}.zip", content_type="application/zip",
        category="TRANSFER_PACKAGE", title=f"Transfer package {t.transfer_number}", student_id=t.student_id,
        institution_id=t.from_institution_id, is_sensitive=True,
    )


def serialize(db: Session, t: m.SchoolTransfer) -> dict[str, Any]:
    insts = {i.id: i.name for i in db.scalars(select(m.Institution).where(
        m.Institution.id.in_([x for x in [t.from_institution_id, t.to_institution_id] if x])))}
    s = db.get(m.Student, t.student_id)
    yg = db.get(m.YearGroup, t.proposed_year_group_id) if t.proposed_year_group_id else None
    return {
        "id": str(t.id), "transfer_number": t.transfer_number, "transfer_type": t.transfer_type, "status": t.status,
        "student_id": str(s.id), "child_id": s.child_id, "student_name": f"{s.legal_first_name} {s.legal_surname}",
        "from_institution_id": str(t.from_institution_id) if t.from_institution_id else None,
        "from_institution": insts.get(t.from_institution_id) if t.from_institution_id else t.external_institution_name
        if t.transfer_type == "INTO_NETWORK" else None,
        "to_institution_id": str(t.to_institution_id) if t.to_institution_id else None,
        "to_institution": insts.get(t.to_institution_id) if t.to_institution_id else t.external_institution_name,
        "external_institution_country": t.external_institution_country,
        "proposed_year_group_id": str(t.proposed_year_group_id) if t.proposed_year_group_id else None,
        "proposed_year_group": yg.name if yg else None,
        "proposed_class_id": str(t.proposed_class_id) if t.proposed_class_id else None,
        "effective_date": t.effective_date.isoformat(), "reason": t.reason, "purpose": t.purpose,
        "record_categories": t.record_categories, "decision_note": t.decision_note,
        "requested_at": t.requested_at.isoformat() if t.requested_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        "package_document_id": str(t.package_document_id) if t.package_document_id else None,
        "package_sha256": t.package_sha256, "created_at": t.created_at.isoformat() if t.created_at else None,
    }



"""Admissions: application, validation, duplicate check, approval and Child ID issue.

A Child ID is issued only when an authorised user approves an application. If the
duplicate check finds a possible existing record, approval is blocked until a person
either links the application to that record (re-admission — no new Child ID) or
explicitly confirms that the child is new.
"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app.services import audit, guardians, identity
from app.services.common import age_on, bad_request, conflict, next_reference
from app.services.students import create_student, enrol

# Expected age on 31 August before the academic year starts, per standard year group code.
EXPECTED_AGE = {"N": 3, "R": 4, **{f"Y{i}": 4 + i for i in range(1, 14)}}

EDITABLE = [
    "legal_first_name", "middle_names", "legal_surname", "preferred_name", "date_of_birth", "preferred_language",
    "address_line1", "town", "postcode", "previous_school", "proposed_year_group_id", "proposed_class_id",
    "proposed_admission_date", "academic_year_id", "guardians", "notes", "entry_route",
]


def _previously_enrolled_here(db: Session, student_id, institution_id) -> bool:
    return db.scalar(select(m.Enrolment.id).where(
        m.Enrolment.student_id == student_id, m.Enrolment.institution_id == institution_id).limit(1)) is not None


def create(db: Session, principal, institution_id: uuid.UUID, data: dict[str, Any], is_demo: bool = False) -> m.Admission:
    adm = m.Admission(
        application_number=next_reference(db, "admission_ref_seq", "ADM"), institution_id=institution_id,
        status="DRAFT", created_by_id=principal.id if principal else None, is_demo=is_demo,
        **{k: data.get(k) for k in EDITABLE if k in data},
    )
    if adm.guardians is None:
        adm.guardians = []
    db.add(adm)
    db.flush()
    audit.record(db, principal, "admission.create", "admission", adm.id, institution_id=institution_id,
                 details={"application_number": adm.application_number})
    return adm


def update(db: Session, principal, adm: m.Admission, data: dict[str, Any]) -> m.Admission:
    if adm.status in {"APPROVED", "REJECTED", "WITHDRAWN"}:
        raise conflict("This application is closed")
    for k, v in data.items():
        if k in EDITABLE:
            setattr(adm, k, v)
    if adm.status in {"VALIDATED", "DUPLICATE_REVIEW"}:
        adm.status = "SUBMITTED"  # material changes require re-validation
    db.flush()
    audit.record(db, principal, "admission.update", "admission", adm.id, institution_id=adm.institution_id,
                 details={"fields": sorted(data)})
    return adm


def validate(db: Session, adm: m.Admission) -> list[str]:
    errors: list[str] = []
    if not adm.legal_first_name or not adm.legal_surname:
        errors.append("Legal first name and surname are required.")
    if adm.date_of_birth is None:
        errors.append("Date of birth is required.")
    elif adm.date_of_birth > date.today():
        errors.append("Date of birth cannot be in the future.")
    if not adm.proposed_year_group_id:
        errors.append("A proposed year group is required.")
    if not adm.academic_year_id:
        errors.append("An academic year is required.")
    if not adm.proposed_admission_date:
        errors.append("A proposed admission date is required.")
    year = db.get(m.AcademicYear, adm.academic_year_id) if adm.academic_year_id else None
    yg = db.get(m.YearGroup, adm.proposed_year_group_id) if adm.proposed_year_group_id else None
    if year and year.institution_id != adm.institution_id:
        errors.append("Academic year belongs to a different school.")
    if yg and yg.institution_id != adm.institution_id:
        errors.append("Year group belongs to a different school.")
    if year and adm.proposed_admission_date and not (year.start_date <= adm.proposed_admission_date <= year.end_date):
        errors.append("Admission date falls outside the selected academic year.")
    if adm.proposed_class_id:
        c = db.get(m.SchoolClass, adm.proposed_class_id)
        if c is None or (yg and c.year_group_id != yg.id) or (year and c.academic_year_id != year.id):
            errors.append("Proposed class does not match the year group and academic year.")
    if yg and year and adm.date_of_birth and yg.code in EXPECTED_AGE:
        age = age_on(adm.date_of_birth, date(year.start_date.year, 8, 31))
        expected = EXPECTED_AGE[yg.code]
        if abs(age - expected) > 1:
            errors.append(f"Age on 31 August ({age}) is unusual for {yg.name} (expected {expected}); "
                          "confirm before approval.")
    gs = adm.guardians or []
    if not gs:
        errors.append("At least one parent/guardian contact is required.")
    for i, g in enumerate(gs, 1):
        if not g.get("first_name") or not g.get("surname"):
            errors.append(f"Guardian {i}: name is required.")
        if not g.get("phone_primary") and not g.get("email"):
            errors.append(f"Guardian {i}: a telephone number or email is required.")
    if gs and not any(g.get("is_emergency_contact") for g in gs):
        errors.append("At least one emergency contact must be identified.")
    return errors


def submit(db: Session, principal, adm: m.Admission) -> m.Admission:
    """Validate and duplicate-check. Moves to VALIDATED, DUPLICATE_REVIEW or stays SUBMITTED with errors."""
    if adm.status in {"APPROVED", "REJECTED", "WITHDRAWN"}:
        raise conflict("This application is closed")
    adm.validation_errors = validate(db, adm)
    adm.status = "SUBMITTED"
    if not adm.validation_errors:
        candidates = identity.find_candidates(db, adm.legal_first_name, adm.legal_surname, adm.date_of_birth,
                                              adm.postcode)
        adm.duplicate_candidates = candidates
        if candidates and not adm.matched_student_id:
            adm.status = "DUPLICATE_REVIEW"
        else:
            adm.status = "VALIDATED"
    db.flush()
    audit.record(db, principal, "admission.submit", "admission", adm.id, institution_id=adm.institution_id,
                 details={"status": adm.status, "errors": len(adm.validation_errors),
                          "duplicate_candidates": len(adm.duplicate_candidates or [])})
    return adm


def resolve_duplicate(db: Session, principal, adm: m.Admission, decision: str,
                      student_id: uuid.UUID | None, note: str) -> m.Admission:
    if adm.status != "DUPLICATE_REVIEW":
        raise conflict("Application is not awaiting duplicate review")
    if not note:
        raise bad_request("Record the reason for the reconciliation decision")
    if decision == "LINK_EXISTING":
        ids = {c["student_id"] for c in adm.duplicate_candidates}
        if not student_id or str(student_id) not in ids:
            raise bad_request("Choose one of the candidate records")
        adm.matched_student_id = student_id
        if _previously_enrolled_here(db, student_id, adm.institution_id):
            adm.entry_route = "READMISSION"
    elif decision == "CONFIRM_NEW":
        adm.matched_student_id = None
    else:
        raise bad_request("decision must be LINK_EXISTING or CONFIRM_NEW")
    adm.status = "VALIDATED"
    adm.notes = ((adm.notes or "") + f"\n[Identity reconciliation] {decision}: {note}").strip()
    db.flush()
    audit.record(db, principal, "admission.duplicate_resolved", "admission", adm.id,
                 institution_id=adm.institution_id, student_id=student_id,
                 details={"decision": decision, "note": note})
    return adm


def approve(db: Session, principal, adm: m.Admission) -> m.Student:
    if adm.status != "VALIDATED":
        raise conflict("Only validated applications can be approved (run validation and resolve duplicates first)")
    if adm.validation_errors:
        raise conflict("Application has unresolved validation errors")
    institution = db.get(m.Institution, adm.institution_id)
    year = db.get(m.AcademicYear, adm.academic_year_id)
    yg = db.get(m.YearGroup, adm.proposed_year_group_id)
    cls = db.get(m.SchoolClass, adm.proposed_class_id) if adm.proposed_class_id else None
    if adm.matched_student_id:
        student = db.get(m.Student, adm.matched_student_id)
        if student.status == "MERGED":
            student = db.get(m.Student, student.merged_into_id)
        # Existing identity reused: a return to the same school is a readmission, otherwise a new admission.
        route = "READMISSION" if _previously_enrolled_here(db, student.id, institution.id) else "ADMISSION"
    else:
        student = create_student(db, principal, institution, {
            "legal_first_name": adm.legal_first_name, "middle_names": adm.middle_names,
            "legal_surname": adm.legal_surname, "preferred_name": adm.preferred_name,
            "date_of_birth": adm.date_of_birth, "preferred_language": adm.preferred_language,
            "address_line1": adm.address_line1, "town": adm.town, "postcode": adm.postcode,
        }, registration_date=adm.proposed_admission_date, is_demo=adm.is_demo)
        route = "ADMISSION"
    enrol(db, principal, student, institution, adm.proposed_admission_date, year, yg, cls, entry_route=route,
          admission_id=adm.id, placement_reason="READMISSION" if route == "READMISSION" else "ADMISSION")
    for g in adm.guardians or []:
        guardians.link_from_application(db, principal, student, g, adm.proposed_admission_date, is_demo=adm.is_demo)
    db.query(m.StudentDocument).filter(m.StudentDocument.admission_id == adm.id).update(
        {m.StudentDocument.student_id: student.id}
    )
    adm.student_id = student.id
    adm.status = "APPROVED"
    adm.decided_by_id = principal.id
    adm.decided_at = datetime.now(UTC)
    db.flush()
    audit.record(db, principal, "admission.approve", "admission", adm.id, student_id=student.id,
                 institution_id=adm.institution_id,
                 details={"child_id": student.child_id, "route": route, "existing_identity": bool(adm.matched_student_id)})
    return student


def decide(db: Session, principal, adm: m.Admission, status: str, reason: str | None) -> m.Admission:
    if status not in {"REJECTED", "WITHDRAWN", "WAITING_LIST"}:
        raise bad_request("Invalid status")
    if adm.status in {"APPROVED", "REJECTED", "WITHDRAWN"}:
        raise conflict("This application is closed")
    if status == "WAITING_LIST":
        pos = db.scalar(select(func.coalesce(func.max(m.Admission.waiting_list_position), 0)).where(
            m.Admission.institution_id == adm.institution_id, m.Admission.status == "WAITING_LIST",
            m.Admission.proposed_year_group_id == adm.proposed_year_group_id,
        ))
        adm.waiting_list_position = pos + 1
    adm.status = status
    adm.decision_reason = reason
    adm.decided_by_id = principal.id
    adm.decided_at = datetime.now(UTC)
    audit.record(db, principal, f"admission.{status.lower()}", "admission", adm.id, institution_id=adm.institution_id,
                 details={"reason": reason})
    return adm


def reopen_from_waiting_list(db: Session, principal, adm: m.Admission) -> m.Admission:
    if adm.status != "WAITING_LIST":
        raise conflict("Not on the waiting list")
    adm.status = "SUBMITTED"
    adm.waiting_list_position = None
    return submit(db, principal, adm)


# ---- bulk import ---------------------------------------------------------------------------
IMPORT_COLUMNS = [
    "legal_first_name", "middle_names", "legal_surname", "preferred_name", "date_of_birth", "preferred_language",
    "address_line1", "town", "postcode", "year_group_code", "class_name", "admission_date", "previous_school",
    "guardian_first_name", "guardian_surname", "guardian_relationship", "guardian_phone", "guardian_email",
]


def _rows_from_upload(filename: str, content: bytes) -> list[dict[str, str]]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        headers = [str(h).strip() if h is not None else "" for h in next(it)]
        rows = []
        for r in it:
            if r is None or all(v is None for v in r):
                continue
            rows.append({headers[i]: ("" if v is None else (v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)))
                         for i, v in enumerate(r) if i < len(headers)})
        return rows
    text = content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def bulk_import(db: Session, principal, institution_id: uuid.UUID, academic_year_id: uuid.UUID, filename: str,
                content: bytes) -> dict[str, Any]:
    """Create applications from CSV/XLSX and run validation + duplicate checks. Nothing is auto-approved."""
    year = db.get(m.AcademicYear, academic_year_id)
    if year is None or year.institution_id != institution_id:
        raise bad_request("Academic year not found for this school")
    ygs = {y.code: y for y in db.scalars(select(m.YearGroup).where(m.YearGroup.institution_id == institution_id))}
    classes = {(c.year_group_id, c.name): c for c in db.scalars(
        select(m.SchoolClass).where(m.SchoolClass.academic_year_id == academic_year_id))}
    rows = _rows_from_upload(filename, content)
    if not rows:
        raise bad_request("No rows found")
    missing = {"legal_first_name", "legal_surname", "date_of_birth", "year_group_code"} - set(rows[0])
    if missing:
        raise bad_request(f"Missing required columns: {', '.join(sorted(missing))}")
    results = []
    for n, row in enumerate(rows, start=2):
        try:
            dob = date.fromisoformat(row["date_of_birth"].strip())
        except ValueError:
            results.append({"row": n, "status": "ERROR", "errors": ["Invalid date_of_birth (use YYYY-MM-DD)"]})
            continue
        yg = ygs.get((row.get("year_group_code") or "").strip())
        cls = classes.get((yg.id, (row.get("class_name") or "").strip())) if yg else None
        try:
            adm_date = date.fromisoformat(row["admission_date"].strip()) if row.get("admission_date") else max(
                year.start_date, date.today()) if year.start_date <= date.today() <= year.end_date else year.start_date
        except ValueError:
            results.append({"row": n, "status": "ERROR", "errors": ["Invalid admission_date"]})
            continue
        guardian = []
        if row.get("guardian_first_name"):
            guardian.append({
                "first_name": row["guardian_first_name"], "surname": row.get("guardian_surname") or "",
                "relationship_type": row.get("guardian_relationship") or "Parent",
                "phone_primary": row.get("guardian_phone") or None, "email": row.get("guardian_email") or None,
                "has_parental_responsibility": True, "is_emergency_contact": True, "can_collect": True,
            })
        adm = create(db, principal, institution_id, {
            "legal_first_name": row["legal_first_name"].strip(), "middle_names": row.get("middle_names") or None,
            "legal_surname": row["legal_surname"].strip(), "preferred_name": row.get("preferred_name") or None,
            "date_of_birth": dob, "preferred_language": row.get("preferred_language") or None,
            "address_line1": row.get("address_line1") or None, "town": row.get("town") or None,
            "postcode": row.get("postcode") or None, "previous_school": row.get("previous_school") or None,
            "academic_year_id": academic_year_id, "proposed_year_group_id": yg.id if yg else None,
            "proposed_class_id": cls.id if cls else None, "proposed_admission_date": adm_date, "guardians": guardian,
        })
        submit(db, principal, adm)
        results.append({"row": n, "application_number": adm.application_number, "admission_id": str(adm.id),
                        "status": adm.status, "errors": adm.validation_errors,
                        "duplicate_candidates": len(adm.duplicate_candidates or [])})
    audit.record(db, principal, "admission.bulk_import", "admission", None, institution_id=institution_id,
                 details={"filename": filename, "rows": len(rows)})
    return {
        "rows": len(rows), "results": results,
        "validated": sum(1 for r in results if r["status"] == "VALIDATED"),
        "duplicate_review": sum(1 for r in results if r["status"] == "DUPLICATE_REVIEW"),
        "with_errors": sum(1 for r in results if r["status"] in {"SUBMITTED", "ERROR"}),
    }


def serialize(db: Session, a: m.Admission) -> dict[str, Any]:
    yg = db.get(m.YearGroup, a.proposed_year_group_id) if a.proposed_year_group_id else None
    cls = db.get(m.SchoolClass, a.proposed_class_id) if a.proposed_class_id else None
    inst = db.get(m.Institution, a.institution_id)
    student = db.get(m.Student, a.student_id) if a.student_id else None
    return {
        "id": str(a.id), "application_number": a.application_number, "status": a.status,
        "institution_id": str(a.institution_id), "institution": inst.name,
        "academic_year_id": str(a.academic_year_id) if a.academic_year_id else None,
        "proposed_year_group_id": str(a.proposed_year_group_id) if a.proposed_year_group_id else None,
        "proposed_year_group": yg.name if yg else None,
        "proposed_class_id": str(a.proposed_class_id) if a.proposed_class_id else None,
        "proposed_class": cls.name if cls else None,
        "proposed_admission_date": a.proposed_admission_date.isoformat() if a.proposed_admission_date else None,
        "entry_route": a.entry_route,
        "legal_first_name": a.legal_first_name, "middle_names": a.middle_names, "legal_surname": a.legal_surname,
        "preferred_name": a.preferred_name, "date_of_birth": a.date_of_birth.isoformat(),
        "preferred_language": a.preferred_language, "address_line1": a.address_line1, "town": a.town,
        "postcode": a.postcode, "previous_school": a.previous_school, "guardians": a.guardians,
        "validation_errors": a.validation_errors, "duplicate_candidates": a.duplicate_candidates,
        "matched_student_id": str(a.matched_student_id) if a.matched_student_id else None,
        "student_id": str(a.student_id) if a.student_id else None,
        "child_id": student.child_id if student else None,
        "waiting_list_position": a.waiting_list_position, "notes": a.notes, "decision_reason": a.decision_reason,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "decided_at": a.decided_at.isoformat() if a.decided_at else None, "is_demo": a.is_demo,
    }

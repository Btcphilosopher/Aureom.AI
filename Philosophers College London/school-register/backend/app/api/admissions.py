from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.core.db import get_db
from app.schemas import AdmissionDecisionIn, AdmissionIn, AdmissionUpdateIn, DuplicateDecisionIn
from app.security.access import Principal
from app.services import admissions, documents
from app.services.common import get_or_404

router = APIRouter(prefix="/admissions", tags=["Admissions"])


def _load(db: Session, principal: Principal, admission_id: str, perm: str) -> m.Admission:
    a = get_or_404(db, m.Admission, admission_id, "Application")
    if not principal.can_at(perm, a.institution_id):
        # Visible but not permitted -> 403; outside the user's scope altogether -> 404 (existence not disclosed).
        if principal.can_at("admissions.read", a.institution_id):
            raise HTTPException(403, f"Missing permission: {perm}")
        raise HTTPException(404, "Application not found")
    return a


@router.get("")
def list_admissions(status: str | None = None, institution_id: uuid.UUID | None = None, q: str | None = None,
                    limit: int = Query(200, le=500), principal: Principal = Depends(require("admissions.read")),
                    db: Session = Depends(get_db)):
    scope = principal.institutions_for("admissions.read")
    query = select(m.Admission)
    if scope is not None:
        query = query.where(m.Admission.institution_id.in_(scope or {uuid.uuid4()}))
    if institution_id:
        query = query.where(m.Admission.institution_id == institution_id)
    if status:
        query = query.where(m.Admission.status.in_(status.split(",")))
    if q:
        like = f"%{q.lower()}%"
        from sqlalchemy import func, or_

        query = query.where(or_(func.lower(m.Admission.legal_surname).like(like),
                                func.lower(m.Admission.legal_first_name).like(like),
                                func.lower(m.Admission.application_number).like(like)))
    rows = db.scalars(query.order_by(m.Admission.created_at.desc()).limit(limit))
    return [admissions.serialize(db, a) for a in rows]


@router.get("/import-template.csv")
def template(principal: Principal = Depends(require("admissions.manage"))):
    sample = ",".join(admissions.IMPORT_COLUMNS) + "\n" + (
        "Ada,,Example,,2021-05-14,English,1 Example Road,London,N1 1AA,R,Oak,,,"
        "Grace,Example,Mother,07700 900000,grace.example@example.org\n")
    return Response(sample, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="admissions-import-template.csv"'})


@router.post("", status_code=201)
def create(body: AdmissionIn, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    principal.require("admissions.manage", body.institution_id)
    data = body.model_dump()
    data["guardians"] = [g for g in data["guardians"]]
    a = admissions.create(db, principal, body.institution_id, data)
    db.commit()
    return admissions.serialize(db, a)


@router.post("/import")
def bulk_import(institution_id: uuid.UUID = Form(...), academic_year_id: uuid.UUID = Form(...),
                file: UploadFile = File(...), principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """CSV or spreadsheet (XLSX) import. Each row becomes a validated application; none are auto-approved."""
    principal.require("admissions.manage", institution_id)
    content = file.file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(400, "Import file too large (5 MB max)")
    result = admissions.bulk_import(db, principal, institution_id, academic_year_id, file.filename or "import.csv", content)
    db.commit()
    return result


@router.get("/{admission_id}")
def get_one(admission_id: str, principal: Principal = Depends(require("admissions.read")), db: Session = Depends(get_db)):
    a = _load(db, principal, admission_id, "admissions.read")
    out = admissions.serialize(db, a)
    out["documents"] = [{"id": str(d.id), "title": d.title, "category": d.category, "filename": d.filename,
                         "uploaded_at": d.uploaded_at.isoformat()}
                        for d in db.scalars(select(m.StudentDocument).where(
                            m.StudentDocument.admission_id == a.id, m.StudentDocument.deleted_at.is_(None)))]
    return out


@router.patch("/{admission_id}")
def update(admission_id: str, body: AdmissionUpdateIn, principal: Principal = Depends(get_principal),
           db: Session = Depends(get_db)):
    a = _load(db, principal, admission_id, "admissions.manage")
    data = body.model_dump(exclude_unset=True)
    admissions.update(db, principal, a, data)
    db.commit()
    return admissions.serialize(db, a)


@router.post("/{admission_id}/submit")
def submit(admission_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Validate the application and check for possible existing records."""
    a = _load(db, principal, admission_id, "admissions.manage")
    admissions.submit(db, principal, a)
    db.commit()
    return admissions.serialize(db, a)


@router.post("/{admission_id}/resolve-duplicate")
def resolve_duplicate(admission_id: str, body: DuplicateDecisionIn, principal: Principal = Depends(get_principal),
                      db: Session = Depends(get_db)):
    a = _load(db, principal, admission_id, "identity.reconcile")
    admissions.resolve_duplicate(db, principal, a, body.decision, body.student_id, body.note)
    db.commit()
    return admissions.serialize(db, a)


@router.post("/{admission_id}/approve")
def approve(admission_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Approve: issues the permanent Child ID (or re-uses the linked one) and adds the child to the register."""
    a = _load(db, principal, admission_id, "admissions.approve")
    s = admissions.approve(db, principal, a)
    db.commit()
    return {"student_id": str(s.id), "child_id": s.child_id, "admission": admissions.serialize(db, a)}


@router.post("/{admission_id}/decision")
def decide(admission_id: str, body: AdmissionDecisionIn, principal: Principal = Depends(get_principal),
           db: Session = Depends(get_db)):
    a = _load(db, principal, admission_id, "admissions.approve" if body.status == "REJECTED" else "admissions.manage")
    admissions.decide(db, principal, a, body.status, body.reason)
    db.commit()
    return admissions.serialize(db, a)


@router.post("/{admission_id}/reopen")
def reopen(admission_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    a = _load(db, principal, admission_id, "admissions.manage")
    admissions.reopen_from_waiting_list(db, principal, a)
    db.commit()
    return admissions.serialize(db, a)


@router.post("/{admission_id}/documents", status_code=201)
def upload_document(admission_id: str, category: str = Form("ADMISSION_FORM"), title: str = Form(...),
                    file: UploadFile = File(...), principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_db)):
    a = _load(db, principal, admission_id, "admissions.manage")
    principal.require("documents.upload", a.institution_id)
    doc = documents.store(db, principal, file.file.read(), filename=file.filename or "document",
                          content_type=file.content_type, category=category, title=title, admission_id=a.id,
                          student_id=a.student_id, institution_id=a.institution_id)
    db.commit()
    return {"id": str(doc.id), "sha256": doc.sha256}

"""Transfers, leaving and the alumni register."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.api.students import load_student
from app.core.db import get_db
from app.schemas import EndPlacementIn, LeavingIn, NoteIn, TransferIn, TransferReviewIn
from app.security.access import Principal
from app.services import documents, leaving, register
from app.services import transfers as ts
from app.services.common import get_or_404

router = APIRouter(tags=["Transfers", "Leaving & alumni"])


def _load_transfer(db: Session, principal: Principal, transfer_id: str) -> m.SchoolTransfer:
    t = get_or_404(db, m.SchoolTransfer, transfer_id, "Transfer")
    if not (principal.can_at("transfer.read", t.from_institution_id) or principal.can_at("transfer.read", t.to_institution_id)):
        raise HTTPException(404, "Transfer not found")
    return t


@router.get("/transfers")
def list_transfers(status: str | None = None, direction: str | None = Query(None, pattern="^(incoming|outgoing)$"),
                   principal: Principal = Depends(require("transfer.read")), db: Session = Depends(get_db)):
    scope = principal.institutions_for("transfer.read")
    q = select(m.SchoolTransfer)
    if scope is not None:
        s = scope or {uuid.uuid4()}
        if direction == "incoming":
            q = q.where(m.SchoolTransfer.to_institution_id.in_(s))
        elif direction == "outgoing":
            q = q.where(m.SchoolTransfer.from_institution_id.in_(s))
        else:
            q = q.where(or_(m.SchoolTransfer.from_institution_id.in_(s), m.SchoolTransfer.to_institution_id.in_(s)))
    if status:
        q = q.where(m.SchoolTransfer.status.in_(status.split(",")))
    return [ts.serialize(db, t) for t in db.scalars(q.order_by(m.SchoolTransfer.created_at.desc()).limit(300))]


@router.post("/transfers", status_code=201)
def initiate(body: TransferIn, principal: Principal = Depends(require("transfer.initiate")), db: Session = Depends(get_db)):
    s = load_student(db, principal, body.student_id, "transfer.read") if body.transfer_type != "INTO_NETWORK" else \
        get_or_404(db, m.Student, body.student_id, "Student")
    t = ts.initiate(db, principal, s, body.model_dump(exclude={"student_id"}))
    db.commit()
    return ts.serialize(db, t)


@router.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: str, principal: Principal = Depends(require("transfer.read")), db: Session = Depends(get_db)):
    t = _load_transfer(db, principal, transfer_id)
    out = ts.serialize(db, t)
    # Receiving schools see a preview limited to the categories the sender selected.
    if t.status in {"REQUESTED", "UNDER_REVIEW", "APPROVED"} and principal.can_at("transfer.approve", t.to_institution_id):
        out["preview"] = ts.package_payload(db, t)
    return out


@router.post("/transfers/{transfer_id}/submit")
def submit(transfer_id: str, principal: Principal = Depends(require("transfer.initiate")), db: Session = Depends(get_db)):
    t = _load_transfer(db, principal, transfer_id)
    if t.from_institution_id:
        principal.require("transfer.initiate", t.from_institution_id)
    ts.submit(db, principal, t)
    db.commit()
    return ts.serialize(db, t)


@router.post("/transfers/{transfer_id}/review")
def review(transfer_id: str, body: TransferReviewIn, principal: Principal = Depends(require("transfer.approve")),
           db: Session = Depends(get_db)):
    t = _load_transfer(db, principal, transfer_id)
    ts.review(db, principal, t, body.decision, body.note, body.year_group_id, body.class_id)
    db.commit()
    return ts.serialize(db, t)


@router.post("/transfers/{transfer_id}/complete")
def complete(transfer_id: str, principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = _load_transfer(db, principal, transfer_id)
    ts.complete(db, principal, t)
    db.commit()
    return ts.serialize(db, t)


@router.post("/transfers/{transfer_id}/cancel")
def cancel(transfer_id: str, body: NoteIn, principal: Principal = Depends(require("transfer.initiate")),
           db: Session = Depends(get_db)):
    t = _load_transfer(db, principal, transfer_id)
    ts.cancel(db, principal, t, body.note)
    db.commit()
    return ts.serialize(db, t)


@router.post("/transfers/{transfer_id}/end-placement")
def end_placement(transfer_id: str, body: EndPlacementIn, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_db)):
    t = _load_transfer(db, principal, transfer_id)
    ts.end_temporary_placement(db, principal, t, body.end_date)
    db.commit()
    return ts.serialize(db, t)


@router.get("/transfers/{transfer_id}/package")
def download_package(transfer_id: str, purpose: str = Query(..., min_length=5),
                     principal: Principal = Depends(require("transfer.initiate")), db: Session = Depends(get_db)):
    """Download the secure transfer package (zip: JSON + PDF + manifest with SHA-256). Logged with purpose."""
    t = _load_transfer(db, principal, transfer_id)
    if not t.package_document_id:
        raise HTTPException(404, "No package generated")
    principal.require("transfer.initiate", t.from_institution_id)
    doc = db.get(m.StudentDocument, t.package_document_id)
    data = documents.read(db, principal, doc, purpose=purpose)
    db.commit()
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{doc.filename}"', "X-Content-SHA256": doc.sha256,
        "Cache-Control": "no-store"})


@router.post("/students/{student_id}/leave", status_code=201)
def record_leaving(student_id: str, body: LeavingIn, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_db)):
    """Record a child leaving their current school. History is preserved; the child moves to the alumni register."""
    s = load_student(db, principal, student_id, "student.read")
    from app.services.students import active_main_enrolment

    enrolment = active_main_enrolment(db, s.id)
    if enrolment is None:
        raise HTTPException(409, "No active enrolment")
    principal.require("leaving.manage", enrolment.institution_id)
    lr = leaving.record_leaving(
        db, principal, enrolment, body.leaving_date, body.leaving_reason, destination_name=body.destination_name,
        destination_institution_id=body.destination_institution_id, destination_country=body.destination_country,
        note=body.note, alumni_contact_consent=body.alumni_contact_consent)
    db.commit()
    return {"leaving_record_id": str(lr.id), "child_id": s.child_id, "status": s.status}


@router.get("/students/{student_id}/leaving-records")
def leaving_records(student_id: str, principal: Principal = Depends(require("student.read")), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    sensitive = principal.has("guardian.read_sensitive") or principal.has("leaving.manage")
    insts = {i.id: i.name for i in db.scalars(select(m.Institution))}
    ygs = {y.id: y.name for y in db.scalars(select(m.YearGroup))}
    rows = db.scalars(select(m.LeavingRecord).where(m.LeavingRecord.student_id == s.id)
                      .order_by(m.LeavingRecord.leaving_date.desc()))
    return [{"id": str(r.id), "school": insts[r.institution_id], "leaving_date": r.leaving_date.isoformat(),
             "leaving_reason": r.leaving_reason, "reason_detail": r.reason_detail if sensitive else None,
             "destination": r.destination_name or insts.get(r.destination_institution_id),
             "destination_country": r.destination_country, "final_year_group": ygs.get(r.final_year_group_id),
             "final_attendance": r.final_attendance,
             "final_report_id": str(r.final_report_id) if r.final_report_id else None} for r in rows]


@router.get("/alumni")
def alumni(q: str | None = None, institution_id: uuid.UUID | None = None, leaving_year: int | None = None,
           page: int = 1, page_size: int = Query(50, le=200), principal: Principal = Depends(require("alumni.read")),
           db: Session = Depends(get_db)):
    """The permanent alumni / historical register of former pupils."""
    return register.alumni_query(db, principal.institutions_for("alumni.read"), q=q, institution_id=institution_id,
                                 leaving_year=leaving_year, page=page, page_size=page_size)

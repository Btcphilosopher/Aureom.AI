"""Documents, reports & analytics, and the AI assistant."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.api.deps import get_principal, require
from app.api.students import load_student
from app.core.db import get_db
from app.schemas import AssistantIn, NoteIn
from app.security.access import Principal
from app.services import assistant, audit, documents, exports, stats
from app.services.common import get_or_404

router = APIRouter(tags=["Documents", "Reports & analytics", "AI assistant"])


# ---- documents -----------------------------------------------------------------------------
def _doc_access(db: Session, principal: Principal, doc: m.StudentDocument) -> None:
    perm = "documents.read_sensitive" if doc.is_sensitive else "documents.read"
    if doc.institution_id:
        if not principal.can_at(perm, doc.institution_id):
            raise HTTPException(404, "Document not found")
    else:
        principal.require(perm)
    if doc.student_id:
        load_student(db, principal, doc.student_id, "student.read")


@router.get("/documents")
def list_documents(student_id: uuid.UUID | None = None, category: str | None = None, q: str | None = None,
                   principal: Principal = Depends(require("documents.read")), db: Session = Depends(get_db)):
    query = select(m.StudentDocument).where(m.StudentDocument.deleted_at.is_(None))
    scope = principal.institutions_for("documents.read")
    if scope is not None:
        query = query.where(m.StudentDocument.institution_id.in_(scope or {uuid.uuid4()}))
    if student_id:
        load_student(db, principal, student_id)
        query = query.where(m.StudentDocument.student_id == student_id)
    if category:
        query = query.where(m.StudentDocument.category == category)
    if q:
        query = query.where(m.StudentDocument.title.ilike(f"%{q}%"))
    if not principal.has("documents.read_sensitive"):
        query = query.where(m.StudentDocument.is_sensitive.is_(False))
    rows = db.scalars(query.order_by(m.StudentDocument.uploaded_at.desc()).limit(300)).all()
    students = {s.id: s for s in db.scalars(select(m.Student).where(m.Student.id.in_([d.student_id for d in rows if d.student_id])))}
    users = {u.id: u.full_name for u in db.scalars(select(m.User))}
    return [{"id": str(d.id), "title": d.title, "category": d.category, "filename": d.filename,
             "content_type": d.content_type, "size_bytes": d.size_bytes, "sha256": d.sha256,
             "is_sensitive": d.is_sensitive, "uploaded_at": d.uploaded_at.isoformat(),
             "uploaded_by": users.get(d.uploaded_by_id),
             "retain_until": d.retain_until.isoformat() if d.retain_until else None,
             "student_id": str(d.student_id) if d.student_id else None,
             "child_id": students[d.student_id].child_id if d.student_id in students else None,
             "student_name": f"{students[d.student_id].legal_first_name} {students[d.student_id].legal_surname}"
             if d.student_id in students else None} for d in rows]


@router.post("/students/{student_id}/documents", status_code=201)
def upload(student_id: str, category: str = Form(...), title: str = Form(...), is_sensitive: bool = Form(False),
           retain_until: date | None = Form(None), file: UploadFile = File(...),
           principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    s = load_student(db, principal, student_id)
    from app.services.students import active_main_enrolment

    enrolment = active_main_enrolment(db, s.id)
    inst_id = enrolment.institution_id if enrolment else db.scalar(
        select(m.Enrolment.institution_id).where(m.Enrolment.student_id == s.id).order_by(m.Enrolment.start_date.desc()))
    principal.require("documents.upload", inst_id)
    if is_sensitive:
        principal.require("documents.read_sensitive", inst_id)
    doc = documents.store(db, principal, file.file.read(), filename=file.filename or "document",
                          content_type=file.content_type, category=category, title=title, student_id=s.id,
                          institution_id=inst_id, is_sensitive=is_sensitive, retain_until=retain_until)
    db.commit()
    return {"id": str(doc.id), "sha256": doc.sha256}


@router.get("/documents/{document_id}/download")
def download(document_id: str, purpose: str | None = None, principal: Principal = Depends(require("documents.read")),
             db: Session = Depends(get_db)):
    doc = get_or_404(db, m.StudentDocument, document_id, "Document")
    _doc_access(db, principal, doc)
    data = documents.read(db, principal, doc, purpose=purpose)
    db.commit()
    return Response(data, media_type=doc.content_type, headers={
        "Content-Disposition": f'attachment; filename="{doc.filename}"', "Cache-Control": "no-store",
        "X-Content-SHA256": doc.sha256})


@router.post("/documents/{document_id}/delete")
def delete(document_id: str, body: NoteIn, principal: Principal = Depends(require("documents.upload")),
           db: Session = Depends(get_db)):
    doc = get_or_404(db, m.StudentDocument, document_id, "Document")
    _doc_access(db, principal, doc)
    if doc.category == "TRANSFER_PACKAGE":
        principal.require("governance.manage")
    documents.soft_delete(db, principal, doc, body.note)
    db.commit()
    return {"ok": True}


# ---- reports & analytics -------------------------------------------------------------------
def _scope(principal: Principal, institution_id: uuid.UUID | None, perm: str = "stats.read") -> set[uuid.UUID] | None:
    scope = principal.institutions_for(perm)
    if institution_id:
        if scope is not None and institution_id not in scope:
            raise HTTPException(403, "Institution outside your scope")
        return {institution_id}
    return scope


@router.get("/dashboard")
def dashboard(institution_id: uuid.UUID | None = None, principal: Principal = Depends(require("stats.read")),
              db: Session = Depends(get_db)):
    scope = _scope(principal, institution_id)
    out = stats.dashboard(db, scope)
    act_q = select(m.AuditLog).where(m.AuditLog.action.notin_(["student.view", "student.search", "auth.login"]))
    if scope is not None:
        act_q = act_q.where(m.AuditLog.institution_id.in_(scope or {uuid.uuid4()}))
    out["recent_activity"] = [
        {"occurred_at": a.occurred_at.isoformat(), "user": a.user_email, "action": a.action, "actor_type": a.actor_type,
         "entity_type": a.entity_type} for a in db.scalars(act_q.order_by(m.AuditLog.id.desc()).limit(12))]
    return out


@router.get("/reports/summary")
def summary(institution_id: uuid.UUID | None = None, academic_year_id: uuid.UUID | None = None,
            anonymise: bool = False, principal: Principal = Depends(require("stats.read")), db: Session = Depends(get_db)):
    scope = _scope(principal, institution_id)
    year_ids = [academic_year_id] if academic_year_id else stats.current_year_ids(db, scope)
    return {
        "population": stats.population_report(db, scope, anonymise=anonymise),
        "year_groups": stats.year_group_breakdown(db, year_ids, anonymise=anonymise),
        "progression": stats.progression_report(db, scope),
        "examinations": stats.exam_outcomes(db, scope, anonymise=anonymise),
        "transfers": stats.transfer_report(db, scope),
        "alumni": stats.alumni_numbers(db, scope),
        "attendance": stats.attendance_report(db, year_ids) if year_ids else None,
    }


REPORTS = {
    "population": ("School population by academic year",
                   ["Academic year", "Pupils on roll", "Admissions", "Transfers in", "Departures", "Transfers out",
                    "Attendance %"]),
    "year_groups": ("Pupils by year group and class", ["School", "Year group", "Class", "Pupils"]),
    "attendance_by_class": ("Attendance by class",
                            ["Year group", "Class", "Possible sessions", "Attendance %", "Authorised", "Unauthorised",
                             "Late"]),
    "examinations": ("Examination outcomes", ["Series", "Qualification", "Grade", "Entries"]),
    "alumni": ("Alumni numbers", ["School", "Leaving year", "Alumni"]),
    "transfers": ("Transfers between schools", ["Year", "Type", "Status", "Count"]),
}


@router.get("/reports/export")
def export_report(report: Literal["population", "year_groups", "attendance_by_class", "examinations", "alumni", "transfers"], fmt: str = Query("csv", pattern="^(csv|xlsx|pdf)$"),
                  institution_id: uuid.UUID | None = None, academic_year_id: uuid.UUID | None = None,
                  term_id: uuid.UUID | None = None, year_group_id: uuid.UUID | None = None,
                  principal: Principal = Depends(require("export.aggregate")), db: Session = Depends(get_db)):
    """Anonymised statistical export (small-cell suppression applied). No pupil-level data."""
    scope = _scope(principal, institution_id, "export.aggregate")
    year_ids = [academic_year_id] if academic_year_id else stats.current_year_ids(db, scope)
    title, headers = REPORTS[report]
    if report == "population":
        rows = [[r["academic_year"], r["pupils_on_roll"], r["admissions"], r["transfers_in"], r["departures"],
                 r["transfers_out"], r["attendance_pct"]] for r in stats.population_report(db, scope, anonymise=True)["rows"]]
    elif report == "year_groups":
        rows = [[r["school"], r["year_group"], r["class_name"], r["pupils"]]
                for r in stats.year_group_breakdown(db, year_ids, anonymise=True)]
    elif report == "attendance_by_class":
        rep = stats.attendance_report(db, year_ids, term_id, year_group_id)
        rows = [[r["year_group"], r["class_name"], r["possible_sessions"], r["attendance_pct"], r["authorised_absences"],
                 r["unauthorised_absences"], r["late"]] for r in rep["by_class"]]
    elif report == "examinations":
        rows = [[r["series"], r["qualification"], r["grade"], r["entries"]] for r in stats.exam_outcomes(db, scope, True)]
    elif report == "alumni":
        rows = [[r["school"], r["leaving_year"], stats.suppress(r["alumni"], True)] for r in stats.alumni_numbers(db, scope)]
    else:
        rows = [[r["year"], r["transfer_type"], r["status"], stats.suppress(r["count"], True)]
                for r in stats.transfer_report(db, scope)]
    rows = [["<suppressed>" if c is None and i > 0 else c for i, c in enumerate(r)] for r in rows]
    audit.record(db, principal, "export.aggregate", "report", report, institution_id=institution_id,
                 details={"format": fmt, "rows": len(rows)})
    db.commit()
    from app.core.config import get_settings

    return exports.render(fmt, title, headers, rows, confidential=False,
                          note=f"Anonymised statistics. Counts between 1 and {get_settings().small_cell_threshold - 1} "
                               "are suppressed.")


@router.get("/reports/incomplete-records")
def incomplete(institution_id: uuid.UUID | None = None, principal: Principal = Depends(require("register.read")),
               db: Session = Depends(get_db)):
    return stats.incomplete_records(db, _scope(principal, institution_id, "register.read"))


# ---- assistant -----------------------------------------------------------------------------
@router.get("/assistant/capabilities")
def capabilities(principal: Principal = Depends(require("ai.use"))):
    from app.core.config import get_settings

    return {"capabilities": assistant.CAPABILITIES, "llm_provider": get_settings().ai_llm_provider,
            "prohibited": sorted({label for _, label in assistant.PROHIBITED})}


@router.post("/assistant/query")
def query(body: AssistantIn, principal: Principal = Depends(require("ai.use")), db: Session = Depends(get_db)):
    """Run an administrative assistant request. Read-only; consequential actions need a human."""
    return assistant.run(db, principal, body.prompt, body.institution_id)

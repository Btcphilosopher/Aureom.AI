from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.db import get_db
from app.security.access import Principal
from app.services import audit, exports, register

ViewName = Literal["complete", "year_group", "class", "teacher", "academic_year", "admission_date", "status",
                   "historical", "recently_transferred", "recently_admitted", "leaving", "alumni"]

router = APIRouter(prefix="/register", tags=["School register"])


def _params(view: ViewName = "complete", q: str | None = None,
            institution_id: uuid.UUID | None = None, year_group_id: uuid.UUID | None = None,
            class_id: uuid.UUID | None = None, teacher_id: uuid.UUID | None = None,
            academic_year_id: uuid.UUID | None = None, status: str | None = None,
            admitted_from: date | None = None, admitted_to: date | None = None,
            sort: str = "surname", direction: str = Query("asc", pattern="^(asc|desc)$")) -> dict:
    return dict(view=view, q=q, institution_id=institution_id, year_group_id=year_group_id, class_id=class_id,
                teacher_id=teacher_id, academic_year_id=academic_year_id, status=status,
                admitted_from=admitted_from, admitted_to=admitted_to, sort=sort, direction=direction)


@router.get("")
def get_register(params: dict = Depends(_params), page: int = 1, page_size: int = Query(50, le=500),
                 principal: Principal = Depends(require("register.read")), db: Session = Depends(get_db)):
    """The universal register. Twelve views, server-side search, filtering, sorting and paging."""
    scope = principal.institutions_for("register.read")
    if params["institution_id"] and scope is not None and params["institution_id"] not in scope:
        raise HTTPException(403, "Institution outside your access scope")
    return register.register_query(db, scope, page=page, page_size=page_size, **params)


@router.get("/export")
def export_register(fmt: str = Query("csv", pattern="^(csv|xlsx|pdf)$"), purpose: str = Query(..., min_length=5),
                    params: dict = Depends(_params), principal: Principal = Depends(require("export.identifiable")),
                    db: Session = Depends(get_db)):
    """Identifiable export. Requires export.identifiable and a stated purpose; logged."""
    scope = principal.institutions_for("export.identifiable")
    if params["institution_id"] and scope is not None and params["institution_id"] not in scope:
        raise HTTPException(403, "Institution outside your access scope")
    data = register.register_query(db, scope, page=1, page_size=500, **params)
    if params["view"] == "alumni":
        headers = ["Child ID", "Name", "Date of birth", "School", "Cohort", "Final year group", "Leaving date",
                   "Reason", "Destination"]
        rows = [[r["child_id"], r["name"], r["date_of_birth"], r["school"], r["cohort"], r["final_year_group"],
                 r["leaving_date"], r["leaving_reason"], r["destination"]] for r in data["items"]]
    else:
        headers = ["Child ID", "Name", "Date of birth", "Year group", "Class", "Registration date", "Status",
                   "School", "Admission no."]
        rows = [[r["child_id"], r["name"], r["date_of_birth"], r["year_group"], r["class_name"], r["registration_date"],
                 r["enrolment_status"], r["school"], r["admission_number"]] for r in data["items"]]
    audit.record(db, principal, "export.register", "register", params["view"], purpose=purpose,
                 institution_id=params["institution_id"],
                 details={"format": fmt, "rows": len(rows), "filters": {k: str(v) for k, v in params.items() if v}})
    db.commit()
    return exports.render(fmt, f"School register {params['view'].replace('_', ' ')}", headers, rows, confidential=True,
                          note=f"Exported by {principal.user.full_name} for: {purpose}. Contains personal data.")

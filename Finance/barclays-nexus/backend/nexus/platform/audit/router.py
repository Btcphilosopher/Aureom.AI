from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.platform.audit import service as audit
from nexus.platform.audit.models import AuditEvent
from nexus.platform.iam.deps import require

router = APIRouter(prefix="/api/v1/audit", tags=["Audit"])


class AuditEventOut(BaseModel):
    id: int
    occurred_at: datetime
    actor_username: str | None
    action: str
    resource_type: str
    resource_id: str | None
    resource_ref: str | None
    outcome: str
    ip: str | None
    request_id: str | None
    details: dict[str, Any]
    hash: str
    prev_hash: str


class AuditPage(BaseModel):
    items: list[AuditEventOut]
    total: int
    page: int
    page_size: int


class VerifyOut(BaseModel):
    valid: bool
    events_checked: int
    head_hash: str
    first_invalid_id: int | None
    problem: str | None
    verified_at: datetime


@router.get("/events", response_model=AuditPage)
def list_events(
    action: str | None = Query(default=None, max_length=64),
    outcome: str | None = Query(default=None, pattern="^(SUCCESS|DENIED|FAILURE)$"),
    actor: str | None = Query(default=None, max_length=64),
    resource_ref: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db), _: Actor = Depends(require("audit.read")),
) -> AuditPage:
    q = select(AuditEvent)
    if action:
        q = q.where(AuditEvent.action.like(f"{action}%"))
    if outcome:
        q = q.where(AuditEvent.outcome == outcome)
    if actor:
        q = q.where(AuditEvent.actor_username == actor.lower())
    if resource_ref:
        q = q.where(AuditEvent.resource_ref == resource_ref)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(q.order_by(AuditEvent.id.desc()).offset((page - 1) * page_size).limit(page_size)).scalars()
    items = [AuditEventOut.model_validate(r, from_attributes=True) for r in rows]
    return AuditPage(items=items, total=total, page=page, page_size=page_size)


@router.post("/verify", response_model=VerifyOut, summary="Recompute and verify the full hash chain")
def verify(db: Session = Depends(get_db), actor: Actor = Depends(require("audit.verify"))) -> VerifyOut:
    result = audit.verify_chain(db)
    audit.record(db, action="audit.verified", resource_type="audit_chain", actor=actor,
                 details={"valid": result.valid, "events_checked": result.events_checked, "head_hash": result.head_hash})
    return VerifyOut(**result.__dict__)

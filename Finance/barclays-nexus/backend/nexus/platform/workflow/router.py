from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.core.errors import NotFound
from nexus.platform.iam import service as iam
from nexus.platform.iam.deps import require
from nexus.platform.workflow import service as workflow
from nexus.platform.workflow.models import ApprovalRequest

router = APIRouter(prefix="/api/v1/approvals", tags=["Approvals"])


class ApprovalOut(BaseModel):
    id: uuid.UUID
    reference: str
    approval_type: str
    subject_type: str
    subject_id: uuid.UUID
    subject_ref: str
    subject_version: int
    status: str
    summary: str
    context: dict[str, Any]
    requested_by: uuid.UUID
    requested_by_name: str | None
    requested_at: datetime
    due_by: datetime | None
    overdue: bool
    decided_by: uuid.UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    decision_comment: str | None
    closed_reason: str | None
    can_decide: bool
    blockers: list[str]


class ApprovalPage(BaseModel):
    items: list[ApprovalOut]
    total: int
    page: int
    page_size: int


class Decision(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    comment: str = Field(min_length=3, max_length=2000)


def render(db: Session, actor: Actor, approvals: list[ApprovalRequest]) -> list[ApprovalOut]:
    names = iam.user_names(db, {a.requested_by for a in approvals} | {a.decided_by for a in approvals})
    now = clock.now()
    out = []
    for a in approvals:
        blockers = workflow.sod_blockers(db, actor, a) if a.status == "PENDING" else []
        out.append(ApprovalOut(
            id=a.id, reference=a.reference, approval_type=a.approval_type, subject_type=a.subject_type,
            subject_id=a.subject_id, subject_ref=a.subject_ref, subject_version=a.subject_version, status=a.status,
            summary=a.summary, context=a.context, requested_by=a.requested_by, requested_by_name=names.get(a.requested_by),
            requested_at=a.requested_at, due_by=a.due_by, overdue=bool(a.status == "PENDING" and a.due_by and a.due_by < now),
            decided_by=a.decided_by, decided_by_name=names.get(a.decided_by) if a.decided_by else None,
            decided_at=a.decided_at, decision_comment=a.decision_comment, closed_reason=a.closed_reason,
            can_decide=a.status == "PENDING" and not blockers, blockers=blockers,
        ))
    return out


@router.get("", response_model=ApprovalPage)
def list_approvals(
    status: str | None = Query(default=None, pattern="^(PENDING|APPROVED|REJECTED|SUPERSEDED|WITHDRAWN)$"),
    approval_type: str | None = Query(default=None, pattern="^(RISK|CREDIT|LEGAL|COMPLIANCE)$"),
    actionable: bool = False, subject_ref: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db), actor: Actor = Depends(require("approval.read")),
) -> ApprovalPage:
    rows, total = workflow.page_visible(db, actor, status=status, approval_type=approval_type,
                                        actionable_only=actionable, subject_ref=subject_ref, page=page,
                                        page_size=page_size)
    return ApprovalPage(items=render(db, actor, rows), total=total, page=page, page_size=page_size)


def _visible(db: Session, actor: Actor, approval: ApprovalRequest) -> ApprovalRequest:
    visible = db.execute(
        select(ApprovalRequest.id).where(ApprovalRequest.id == approval.id, workflow.visible_filter(actor))
    ).first()
    if visible is None:
        raise NotFound("Approval not found")
    return approval


@router.get("/{reference}", response_model=ApprovalOut)
def get_approval(reference: str, db: Session = Depends(get_db), actor: Actor = Depends(require("approval.read"))) -> ApprovalOut:
    approval = _visible(db, actor, workflow.get_by_ref(db, reference.upper()))
    return render(db, actor, [approval])[0]


@router.post("/{reference}/decision", response_model=ApprovalOut, summary="Approve or reject (maker-checker enforced)")
def decide(reference: str, body: Decision, db: Session = Depends(get_db),
           actor: Actor = Depends(require("approval.read"))) -> ApprovalOut:
    approval = _visible(db, actor, workflow.get_by_ref(db, reference.upper()))
    decided = workflow.decide(db, actor, approval.id, approve=body.decision == "APPROVE", comment=body.comment)
    return render(db, actor, [decided])[0]

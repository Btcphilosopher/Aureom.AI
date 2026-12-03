"""Generic maker-checker approvals engine.

Business modules create approvals for a *specific version* of a subject record and register hooks:

* ``register_visibility(subject_type, fn)`` — SQL subquery of subject ids the actor may see (ABAC);
* ``register_decision_hook(subject_type, fn)`` — called in the same DB transaction after a decision.

Segregation-of-duties rules (all enforced here, plus a DB check constraint for maker ≠ checker):
1. decider holds ``approval.decide.<TYPE>``;
2. decider is neither the requester nor the subject owner;
3. a person decides at most one approval per subject version (four eyes across functions);
4. decisions need a comment and are final.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from nexus.core import clock, ids
from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.core.errors import Conflict, Forbidden, NotFound, SegregationOfDuties, ValidationFailed
from nexus.platform.audit import service as audit
from nexus.platform.events import service as events
from nexus.platform.iam import service as iam
from nexus.platform.notifications import service as notifications
from nexus.platform.workflow.models import ApprovalRequest

VisibilityFn = Callable[[Actor], Select]
DecisionHook = Callable[[Session, Actor, ApprovalRequest], None]

_visibility: dict[str, VisibilityFn] = {}
_decision_hooks: dict[str, list[DecisionHook]] = {}
_subject_lockers: dict[str, Callable[[Session, uuid.UUID], None]] = {}


def register_visibility(subject_type: str, fn: VisibilityFn) -> None:
    _visibility[subject_type] = fn


def register_subject_locker(subject_type: str, fn: Callable[[Session, uuid.UUID], None]) -> None:
    """Lock the subject row before the approval row, matching the lock order of subject-side operations."""
    _subject_lockers[subject_type] = fn


def register_decision_hook(subject_type: str, fn: DecisionHook) -> None:
    hooks = _decision_hooks.setdefault(subject_type, [])
    if fn not in hooks:
        hooks.append(fn)


def create(
    db: Session, actor: Actor, *, approval_type: str, subject_type: str, subject_id: uuid.UUID, subject_ref: str,
    subject_version: int, subject_owner_id: uuid.UUID | None, summary: str, context: dict[str, Any] | None = None,
) -> ApprovalRequest:
    now = clock.now()
    approval = ApprovalRequest(
        reference=ids.approval_ref(db), approval_type=approval_type, subject_type=subject_type,
        subject_id=subject_id, subject_ref=subject_ref, subject_version=subject_version,
        subject_owner_id=subject_owner_id, summary=summary, context=context or {}, status="PENDING",
        requested_by=actor.user_id, requested_at=now, due_by=now + timedelta(hours=get_settings().approval_sla_hours),
    )
    db.add(approval)
    db.flush()
    notifications.notify(
        db, iam.users_with_permission(db, f"approval.decide.{approval_type}"),
        category="APPROVAL", severity="ACTION", title=f"{approval_type.title()} approval requested: {subject_ref}",
        body=summary, link=f"/approvals?ref={approval.reference}", resource_type="approval",
        resource_ref=approval.reference, exclude=[actor.user_id, *( [subject_owner_id] if subject_owner_id else [])],
    )
    events.publish(db, "approval.requested", "approval", approval.id, _event_payload(approval))
    audit.record(db, action="approval.requested", resource_type="approval", resource_id=approval.id,
                 resource_ref=approval.reference, actor=actor,
                 details={"type": approval_type, "subject": subject_ref, "subject_version": subject_version})
    return approval


def get(db: Session, approval_id: uuid.UUID) -> ApprovalRequest:
    approval = db.get(ApprovalRequest, approval_id)
    if approval is None:
        raise NotFound("Approval not found")
    return approval


def get_by_ref(db: Session, reference: str) -> ApprovalRequest:
    approval = db.execute(select(ApprovalRequest).where(ApprovalRequest.reference == reference)).scalar_one_or_none()
    if approval is None:
        raise NotFound("Approval not found")
    return approval


def sod_blockers(db: Session, actor: Actor, approval: ApprovalRequest) -> list[str]:
    """Reasons the actor may not decide this approval (empty list = may decide)."""
    reasons = []
    if not actor.has(f"approval.decide.{approval.approval_type}"):
        reasons.append(f"Requires permission approval.decide.{approval.approval_type}")
    if approval.requested_by == actor.user_id:
        reasons.append("You requested this approval (maker cannot be checker)")
    if approval.subject_owner_id == actor.user_id:
        reasons.append(f"You own {approval.subject_ref}")
    other = db.execute(
        select(ApprovalRequest.reference, ApprovalRequest.approval_type).where(
            ApprovalRequest.subject_id == approval.subject_id,
            ApprovalRequest.subject_version == approval.subject_version,
            ApprovalRequest.decided_by == actor.user_id,
            ApprovalRequest.id != approval.id,
        )
    ).first()
    if other:
        reasons.append(f"You already decided {other.approval_type.lower()} approval {other.reference} on this version")
    return reasons


def decide(db: Session, actor: Actor, approval_id: uuid.UUID, *, approve: bool, comment: str) -> ApprovalRequest:
    head = db.execute(
        select(ApprovalRequest.subject_type, ApprovalRequest.subject_id).where(ApprovalRequest.id == approval_id)
    ).first()
    if head is None:
        raise NotFound("Approval not found")
    if locker := _subject_lockers.get(head.subject_type):
        locker(db, head.subject_id)
    approval = db.execute(
        select(ApprovalRequest).where(ApprovalRequest.id == approval_id).with_for_update()
    ).scalar_one_or_none()
    if approval is None:
        raise NotFound("Approval not found")
    if not comment or len(comment.strip()) < 3:
        raise ValidationFailed("A decision comment is required", code="COMMENT_REQUIRED")
    if approval.status != "PENDING":
        raise Conflict(f"Approval is {approval.status.lower()} and can no longer be decided", code="APPROVAL_CLOSED")
    blockers = sod_blockers(db, actor, approval)
    if blockers:
        audit.record_failure(action="approval.decide", resource_type="approval", resource_id=approval.id,
                             resource_ref=approval.reference, actor=actor, details={"blockers": blockers})
        if not actor.has(f"approval.decide.{approval.approval_type}"):
            raise Forbidden(blockers[0], code="PERMISSION_DENIED")
        raise SegregationOfDuties("; ".join(blockers), extra={"blockers": blockers})

    approval.status = "APPROVED" if approve else "REJECTED"
    approval.decided_by, approval.decided_at = actor.user_id, clock.now()
    approval.decision_comment = comment.strip()
    db.flush()

    for hook in _decision_hooks.get(approval.subject_type, []):
        hook(db, actor, approval)

    notifications.notify(
        db, [approval.requested_by, *([approval.subject_owner_id] if approval.subject_owner_id else [])],
        category="APPROVAL", severity="INFO" if approve else "WARNING",
        title=f"{approval.approval_type.title()} approval {approval.status.lower()}: {approval.subject_ref}",
        body=f"{actor.full_name}: {approval.decision_comment}", link=f"/transactions/{approval.subject_ref}",
        resource_type="approval", resource_ref=approval.reference, exclude=[actor.user_id],
    )
    events.publish(db, "approval.decided", "approval", approval.id, _event_payload(approval))
    audit.record(db, action="approval.decided", resource_type="approval", resource_id=approval.id,
                 resource_ref=approval.reference, actor=actor,
                 details={"decision": approval.status, "subject": approval.subject_ref,
                          "subject_version": approval.subject_version, "comment": approval.decision_comment})
    return approval


def close_open(db: Session, actor: Actor, *, subject_id: uuid.UUID, status: str, reason: str,
               below_version: int | None = None) -> list[ApprovalRequest]:
    """Mark PENDING approvals of a subject as SUPERSEDED or WITHDRAWN (e.g. after reopening or cancellation)."""
    assert status in ("SUPERSEDED", "WITHDRAWN")
    q = select(ApprovalRequest).where(ApprovalRequest.subject_id == subject_id, ApprovalRequest.status == "PENDING")
    if below_version is not None:
        q = q.where(ApprovalRequest.subject_version < below_version)
    closed = list(db.execute(q.with_for_update()).scalars())
    for approval in closed:
        approval.status, approval.closed_reason = status, reason[:255]
        events.publish(db, "approval.closed", "approval", approval.id, _event_payload(approval))
    if closed:
        db.flush()
        audit.record(db, action=f"approval.{status.lower()}", resource_type="approval", actor=actor,
                     resource_ref=closed[0].subject_ref,
                     details={"approvals": [a.reference for a in closed], "reason": reason})
    return closed


def for_subject(db: Session, subject_id: uuid.UUID) -> list[ApprovalRequest]:
    return list(db.execute(
        select(ApprovalRequest).where(ApprovalRequest.subject_id == subject_id).order_by(ApprovalRequest.requested_at)
    ).scalars())


def approved_types(db: Session, subject_id: uuid.UUID, version: int) -> set[str]:
    return set(db.execute(
        select(ApprovalRequest.approval_type).where(
            ApprovalRequest.subject_id == subject_id, ApprovalRequest.subject_version == version,
            ApprovalRequest.status == "APPROVED",
        )
    ).scalars())


def visible_filter(actor: Actor):
    """SQL condition limiting approvals to those whose subject the actor may see."""
    clauses = [ApprovalRequest.requested_by == actor.user_id]
    for subject_type, fn in _visibility.items():
        clauses.append(and_(ApprovalRequest.subject_type == subject_type, ApprovalRequest.subject_id.in_(fn(actor))))
    return or_(*clauses)


def _visible_query(
    actor: Actor, *, status: str | None, approval_type: str | None, actionable_only: bool, subject_ref: str | None,
) -> Select:
    q = select(ApprovalRequest).where(visible_filter(actor))
    if status:
        q = q.where(ApprovalRequest.status == status)
    if approval_type:
        q = q.where(ApprovalRequest.approval_type == approval_type)
    if subject_ref:
        q = q.where(ApprovalRequest.subject_ref == subject_ref)
    if actionable_only:
        decidable = [t.split(".")[-1] for t in actor.permissions if t.startswith("approval.decide.")]
        q = q.where(
            ApprovalRequest.status == "PENDING",
            ApprovalRequest.approval_type.in_(decidable),
            ApprovalRequest.requested_by != actor.user_id,
            or_(ApprovalRequest.subject_owner_id.is_(None), ApprovalRequest.subject_owner_id != actor.user_id),
        )
    return q


_ORDER = (ApprovalRequest.status != "PENDING", ApprovalRequest.requested_at.desc(), ApprovalRequest.reference.desc())


def list_visible(
    db: Session, actor: Actor, *, status: str | None = None, approval_type: str | None = None,
    actionable_only: bool = False, subject_ref: str | None = None, limit: int = 200,
) -> list[ApprovalRequest]:
    q = _visible_query(actor, status=status, approval_type=approval_type, actionable_only=actionable_only,
                       subject_ref=subject_ref)
    return list(db.execute(q.order_by(*_ORDER).limit(limit)).scalars())


def page_visible(
    db: Session, actor: Actor, *, status: str | None = None, approval_type: str | None = None,
    actionable_only: bool = False, subject_ref: str | None = None, page: int = 1, page_size: int = 50,
) -> tuple[list[ApprovalRequest], int]:
    q = _visible_query(actor, status=status, approval_type=approval_type, actionable_only=actionable_only,
                       subject_ref=subject_ref)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(q.order_by(*_ORDER).offset((page - 1) * page_size).limit(page_size)).scalars()
    return list(rows), total


def pending_counts(db: Session, actor: Actor) -> dict[str, int]:
    rows = db.execute(
        select(ApprovalRequest.approval_type, func.count())
        .where(visible_filter(actor), ApprovalRequest.status == "PENDING")
        .group_by(ApprovalRequest.approval_type)
    ).all()
    return {t: n for t, n in rows}


def _event_payload(a: ApprovalRequest) -> dict[str, Any]:
    return {
        "reference": a.reference, "approval_type": a.approval_type, "status": a.status,
        "subject_type": a.subject_type, "subject_id": str(a.subject_id), "subject_ref": a.subject_ref,
        "subject_version": a.subject_version,
    }


def search_provider(db: Session, actor: Actor, q: str, limit: int):
    from nexus.platform.search.service import SearchHit, like_pattern

    pat = like_pattern(q)
    rows = db.execute(
        select(ApprovalRequest).where(visible_filter(actor), or_(ApprovalRequest.reference.ilike(pat),
                                                                  ApprovalRequest.subject_ref.ilike(pat)))
        .order_by(ApprovalRequest.requested_at.desc()).limit(limit)
    ).scalars()
    return [SearchHit("approval", str(a.id), a.reference, f"{a.approval_type.title()} approval · {a.subject_ref}",
                      f"{a.status.title()} · v{a.subject_version}", f"/approvals?ref={a.reference}") for a in rows]

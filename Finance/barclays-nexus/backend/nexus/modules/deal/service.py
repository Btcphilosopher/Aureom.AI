"""Nexus Transaction Record service.

Every change follows the same order so locks are always taken consistently:
lock transaction row → validate → mutate → append transaction event → approvals / notifications →
outbox → audit (audit last: it takes the chain lock).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from nexus.core import clock, ids
from nexus.core.context import Actor
from nexus.core.errors import Conflict, Forbidden, GuardFailed, NotFound, ValidationFailed
from nexus.modules.crm import service as clients
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal import lifecycle, policy
from nexus.modules.deal.models import (
    PRE_TRADE_STAGES, PRODUCT_FAMILIES, STALE_AFTER_DAYS, TERMS_EDITABLE_STAGES, Stage, Transaction, TransactionEvent,
)
from nexus.platform.audit import service as audit
from nexus.platform.events import service as events
from nexus.platform.iam.models import User
from nexus.platform.notifications import service as notifications
from nexus.platform.refdata import service as refdata
from nexus.platform.refdata.models import Desk
from nexus.platform.search.service import SearchHit, like_pattern
from nexus.platform.workflow import service as workflow
from nexus.platform.workflow.models import ApprovalRequest

# Fields whose change alters the economics (and therefore invalidates approvals by bumping ``version``).
ECONOMIC_FIELDS = ("product_family", "product_type", "notional", "currency", "effective_date", "maturity_date", "terms")
DESCRIPTIVE_FIELDS = ("title", "description", "indicative_revenue", "indicative_revenue_currency", "desk_id")


# --- Reads ----------------------------------------------------------------------------------------------------

def _load(db: Session, actor: Actor, txn_id: uuid.UUID, *, for_update: bool = False) -> tuple[Transaction, LegalEntity]:
    q = select(Transaction).where(Transaction.id == txn_id)
    if for_update:
        q = q.with_for_update()
    txn = db.execute(q).scalar_one_or_none()
    if txn is None:
        raise NotFound("Transaction not found")
    client = db.get(LegalEntity, txn.client_id)
    assert client is not None
    if not policy.can_read(actor, txn, client):
        audit.record_failure(action="transaction.read", resource_type="transaction", resource_id=txn.id,
                             resource_ref=txn.reference, actor=actor, details={"reason": "data_scope"})
        raise NotFound("Transaction not found")
    return txn, client


def get(db: Session, actor: Actor, txn_id: uuid.UUID) -> tuple[Transaction, LegalEntity]:
    return _load(db, actor, txn_id)


def resolve_ref(db: Session, reference: str) -> uuid.UUID:
    txn_id = db.execute(select(Transaction.id).where(Transaction.reference == reference.upper())).scalar_one_or_none()
    if txn_id is None:
        raise NotFound("Transaction not found")
    return txn_id


def _list_query(actor: Actor) -> Select:
    return (
        select(Transaction, LegalEntity.legal_name, LegalEntity.reference, Desk.code, User.full_name)
        .join(LegalEntity, LegalEntity.id == Transaction.client_id)
        .join(Desk, Desk.id == Transaction.desk_id)
        .join(User, User.id == Transaction.owner_id)
        .where(policy.visible_condition(actor))
    )


@dataclass
class ListFilters:
    q: str | None = None
    stages: list[str] | None = None
    client_id: uuid.UUID | None = None
    desk_id: uuid.UUID | None = None
    product_family: str | None = None
    owner_id: uuid.UUID | None = None
    stale: bool = False
    page: int = 1
    page_size: int = 50
    sort: str = "-updated_at"


_SORTS = {
    "updated_at": Transaction.updated_at, "created_at": Transaction.created_at, "notional": Transaction.notional,
    "maturity_date": Transaction.maturity_date, "reference": Transaction.reference, "stage": Transaction.stage,
}


def list_transactions(db: Session, actor: Actor, f: ListFilters) -> tuple[list[Any], int]:
    stmt = _list_query(actor)
    if f.q:
        pat = like_pattern(f.q)
        stmt = stmt.where(or_(Transaction.reference.ilike(pat), Transaction.title.ilike(pat),
                              Transaction.product_type.ilike(pat), LegalEntity.legal_name.ilike(pat)))
    if f.stages:
        stmt = stmt.where(Transaction.stage.in_(f.stages))
    if f.client_id:
        stmt = stmt.where(Transaction.client_id == f.client_id)
    if f.desk_id:
        stmt = stmt.where(Transaction.desk_id == f.desk_id)
    if f.product_family:
        stmt = stmt.where(Transaction.product_family == f.product_family)
    if f.owner_id:
        stmt = stmt.where(Transaction.owner_id == f.owner_id)
    if f.stale:
        stmt = stmt.where(Transaction.stage.in_([s.value for s in PRE_TRADE_STAGES]),
                          Transaction.updated_at <= clock.now() - timedelta(days=STALE_AFTER_DAYS))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    col = _SORTS.get(f.sort.lstrip("-"), Transaction.updated_at)
    order = col.desc().nulls_last() if f.sort.startswith("-") else col.asc().nulls_last()
    rows = db.execute(stmt.order_by(order, Transaction.reference).offset((f.page - 1) * f.page_size).limit(f.page_size)).all()
    return list(rows), total


def history(db: Session, txn_id: uuid.UUID) -> list[TransactionEvent]:
    return list(db.execute(
        select(TransactionEvent).where(TransactionEvent.transaction_id == txn_id).order_by(TransactionEvent.sequence)
    ).scalars())


def available_transitions(db: Session, actor: Actor, txn: Transaction, client: LegalEntity) -> list[lifecycle.Evaluation]:
    ctx = lifecycle.GuardContext(db, actor, txn, client)
    return [lifecycle.evaluate(rule, ctx, check_inputs=False) for rule in lifecycle.rules_from(Stage(txn.stage))]


# --- Writes ---------------------------------------------------------------------------------------------------

def _append_event(db: Session, actor: Actor | None, txn: Transaction, event_type: str, summary: str, *,
                  from_stage: str | None = None, to_stage: str | None = None, data: dict[str, Any] | None = None) -> TransactionEvent:
    seq = (db.execute(select(func.max(TransactionEvent.sequence)).where(TransactionEvent.transaction_id == txn.id)).scalar() or 0) + 1
    event = TransactionEvent(
        transaction_id=txn.id, sequence=seq, event_type=event_type, from_stage=from_stage, to_stage=to_stage,
        version=txn.version, actor_id=actor.user_id if actor else None, actor_name=actor.full_name if actor else "System",
        occurred_at=clock.now(), summary=summary[:255], data=data or {},
    )
    db.add(event)
    return event


def _txn_payload(txn: Transaction, **extra: Any) -> dict[str, Any]:
    return {
        "reference": txn.reference, "title": txn.title, "stage": txn.stage, "version": txn.version,
        "client_id": str(txn.client_id), "desk_id": str(txn.desk_id), "owner_id": str(txn.owner_id), **extra,
    }


def _validate_terms(db: Session, data: dict[str, Any]) -> None:
    if "product_family" in data and data["product_family"] not in PRODUCT_FAMILIES:
        raise ValidationFailed(f"product_family must be one of {', '.join(PRODUCT_FAMILIES)}")
    for ccy_field in ("currency", "indicative_revenue_currency"):
        if data.get(ccy_field):
            data[ccy_field] = refdata.require_currency(db, data[ccy_field])
    if data.get("notional") is not None and Decimal(data["notional"]) <= 0:
        raise ValidationFailed("Notional must be positive", code="INVALID_NOTIONAL")
    eff, mat = data.get("effective_date"), data.get("maturity_date")
    if eff and mat and mat <= eff:
        raise ValidationFailed("Maturity date must be after the effective date", code="INVALID_DATES")
    if data.get("desk_id"):
        refdata.get_desk(db, data["desk_id"])


def create(db: Session, actor: Actor, data: dict[str, Any], *, is_synthetic: bool = False) -> Transaction:
    data = {k: v for k, v in data.items() if v is not None}
    client = clients.get(db, actor, data["client_id"])
    if client.status in ("OFFBOARDED", "SUSPENDED"):
        raise ValidationFailed(f"Cannot open a transaction for a {client.status.lower()} client", code="CLIENT_NOT_ELIGIBLE")
    _validate_terms(db, data)
    now = clock.now()
    data["terms"] = data.get("terms") or {}
    txn = Transaction(
        **data, reference=ids.transaction_ref(db), stage=Stage.ORIGINATION.value, version=1, row_version=1,
        owner_id=actor.user_id, created_by=actor.user_id, created_at=now, updated_at=now, stage_entered_at=now,
        is_synthetic=is_synthetic,
    )
    db.add(txn)
    db.flush()
    _append_event(db, actor, txn, "CREATED", f"Enquiry registered for {client.legal_name}", to_stage=txn.stage,
                  data={"notional": _s(txn.notional), "currency": txn.currency, "product_type": txn.product_type})
    events.publish(db, "transaction.created", "transaction", txn.id, _txn_payload(txn, client_name=client.legal_name))
    audit.record(db, action="transaction.created", resource_type="transaction", resource_id=txn.id,
                 resource_ref=txn.reference, actor=actor, details={"client": client.reference, "title": txn.title})
    return txn


def _check_row_version(txn: Transaction, expected: int) -> None:
    if txn.row_version != expected:
        raise Conflict("Transaction was modified by someone else; reload and retry", code="STALE_VERSION",
                       extra={"current_row_version": txn.row_version})


def amend_terms(db: Session, actor: Actor, txn_id: uuid.UUID, changes: dict[str, Any]) -> Transaction:
    expected = changes.pop("expected_row_version")
    txn, client = _load(db, actor, txn_id, for_update=True)
    _check_row_version(txn, expected)
    stage = Stage(txn.stage)
    owner_originating = stage == Stage.ORIGINATION and txn.owner_id == actor.user_id and actor.has("transaction.originate")
    if not (actor.has("transaction.structure") or owner_originating):
        audit.record_failure(action="transaction.amend", resource_type="transaction", resource_id=txn.id,
                             resource_ref=txn.reference, actor=actor, details={"reason": "permission", "stage": txn.stage})
        raise Forbidden("Amending terms requires transaction.structure (or ownership during origination)",
                        code="PERMISSION_DENIED")
    if stage not in TERMS_EDITABLE_STAGES:
        raise Conflict(
            f"Terms cannot be amended in {stage.value}. Reopen the transaction for restructuring first."
            if stage in (Stage.RISK_REVIEW, Stage.DOCUMENTATION) else f"Terms cannot be amended in {stage.value}",
            code="TERMS_LOCKED",
        )
    changes = {k: v for k, v in changes.items() if k in ECONOMIC_FIELDS + DESCRIPTIVE_FIELDS}
    columns = Transaction.__table__.c
    required = sorted(k for k, v in changes.items() if v is None and not columns[k].nullable)
    if required:
        raise ValidationFailed(f"{', '.join(required)} cannot be cleared", code="REQUIRED_FIELD")
    merged = {"effective_date": txn.effective_date, "maturity_date": txn.maturity_date, **changes}
    _validate_terms(db, merged)
    for k in ("currency", "indicative_revenue_currency"):
        if k in changes and changes[k]:
            changes[k] = merged[k]

    diff: dict[str, Any] = {}
    for field, value in changes.items():
        current = getattr(txn, field)
        if field in ("notional", "indicative_revenue") and value is not None:
            value = Decimal(value)
        if current != value:
            diff[field] = {"from": _s(current), "to": _s(value)}
            setattr(txn, field, value)
    if not diff:
        return txn
    economic = any(f in ECONOMIC_FIELDS for f in diff)
    old_version = txn.version
    if economic:
        txn.version += 1
    txn.row_version += 1
    txn.updated_at = clock.now()
    db.flush()
    if economic:
        # Defensive: approvals can only be pending in later stages, but never leave one bound to a stale version.
        workflow.close_open(db, actor, subject_id=txn.id, status="SUPERSEDED",
                            reason=f"Terms amended to version {txn.version}", below_version=txn.version)
    summary = (f"Terms amended: version {old_version} → {txn.version}" if economic else "Details updated") + \
        f" ({', '.join(sorted(diff))})"
    _append_event(db, actor, txn, "TERMS_AMENDED" if economic else "DETAILS_UPDATED", summary, data={"diff": diff})
    events.publish(db, "transaction.amended", "transaction", txn.id, _txn_payload(txn, fields=sorted(diff)))
    audit.record(db, action="transaction.amended", resource_type="transaction", resource_id=txn.id,
                 resource_ref=txn.reference, actor=actor, details={"diff": diff, "version": txn.version})
    return txn


def transition(db: Session, actor: Actor, txn_id: uuid.UUID, *, target: str, expected_row_version: int,
               reason: str | None = None, trade_date: date | None = None) -> Transaction:
    txn, client = _load(db, actor, txn_id, for_update=True)
    _check_row_version(txn, expected_row_version)
    try:
        target_stage = Stage(target)
    except ValueError:
        raise ValidationFailed(f"Unknown stage {target}") from None
    source = Stage(txn.stage)
    rule = lifecycle.RULES.get((source, target_stage))
    if rule is None:
        raise Conflict(f"No transition from {source.value} to {target_stage.value}", code="INVALID_TRANSITION")

    ctx = lifecycle.GuardContext(db, actor, txn, client, reason=reason, trade_date=trade_date)
    ev = lifecycle.evaluate(rule, ctx, check_inputs=True)
    if not ev.permitted:
        audit.record_failure(action="transaction.transition", resource_type="transaction", resource_id=txn.id,
                             resource_ref=txn.reference, actor=actor,
                             details={"from": source.value, "to": target_stage.value, "required": rule.permission})
        raise Forbidden(f"Requires permission {rule.permission}", code="PERMISSION_DENIED",
                        extra={"required": [rule.permission]})
    if ev.blockers:
        audit.record_failure(action="transaction.transition", resource_type="transaction", resource_id=txn.id,
                             resource_ref=txn.reference, actor=actor, outcome="FAILURE",
                             details={"from": source.value, "to": target_stage.value, "blockers": ev.blockers})
        raise GuardFailed("; ".join(ev.blockers), extra={"blockers": ev.blockers})

    now = clock.now()
    txn.stage, txn.stage_entered_at, txn.updated_at = target_stage.value, now, now
    txn.row_version += 1
    if rule.requires_trade_date:
        txn.trade_date = trade_date
    if target_stage in (Stage.CANCELLED, Stage.TERMINATED) or (target_stage == Stage.CLOSED and reason):
        txn.closure_reason = reason
    db.flush()

    summary = f"{rule.label}: {source.value} → {target_stage.value}"
    data: dict[str, Any] = {}
    if reason:
        data["reason"] = reason
    if trade_date:
        data["trade_date"] = trade_date.isoformat()
    _append_event(db, actor, txn, "STAGE_CHANGED", summary, from_stage=source.value, to_stage=target_stage.value, data=data)

    if rule.kind == "back":
        closed = workflow.close_open(db, actor, subject_id=txn.id, status="SUPERSEDED", reason=f"Reopened: {reason}")
        if closed:
            _append_event(db, actor, txn, "APPROVALS_SUPERSEDED",
                          f"{len(closed)} pending approval(s) superseded", data={"approvals": [a.reference for a in closed]})
    elif target_stage == Stage.CANCELLED:
        closed = workflow.close_open(db, actor, subject_id=txn.id, status="WITHDRAWN", reason=f"Cancelled: {reason}")
        if closed:
            _append_event(db, actor, txn, "APPROVALS_WITHDRAWN",
                          f"{len(closed)} pending approval(s) withdrawn", data={"approvals": [a.reference for a in closed]})

    for approval_type in rule.open_approvals:
        _open_approval(db, actor, txn, client, approval_type)

    if txn.owner_id != actor.user_id:
        notifications.notify(db, [txn.owner_id], category="TRANSACTION", title=f"{txn.reference} moved to {target_stage.value.replace('_', ' ').title()}",
                             body=f"{actor.full_name}: {rule.label}", link=f"/transactions/{txn.reference}",
                             resource_type="transaction", resource_ref=txn.reference)
    events.publish(db, "transaction.stage_changed", "transaction", txn.id,
                   _txn_payload(txn, from_stage=source.value, to_stage=target_stage.value))
    audit.record(db, action="transaction.transition", resource_type="transaction", resource_id=txn.id,
                 resource_ref=txn.reference, actor=actor,
                 details={"from": source.value, "to": target_stage.value, "version": txn.version, **data})
    return txn


def _open_approval(db: Session, actor: Actor, txn: Transaction, client: LegalEntity, approval_type: str) -> None:
    existing = db.execute(select(ApprovalRequest.id).where(
        ApprovalRequest.subject_id == txn.id, ApprovalRequest.subject_version == txn.version,
        ApprovalRequest.approval_type == approval_type, ApprovalRequest.status.in_(("PENDING", "APPROVED")),
    )).first()
    if existing:
        return
    approval = workflow.create(
        db, actor, approval_type=approval_type, subject_type="transaction", subject_id=txn.id,
        subject_ref=txn.reference, subject_version=txn.version, subject_owner_id=txn.owner_id,
        summary=f"{txn.title} — {client.legal_name} — {txn.currency or ''} {_fmt(txn.notional)} (v{txn.version})",
        context={"client": client.reference, "client_name": client.legal_name, "product_family": txn.product_family,
                 "product_type": txn.product_type, "notional": _s(txn.notional), "currency": txn.currency,
                 "maturity_date": txn.maturity_date.isoformat() if txn.maturity_date else None,
                 "client_kyc_status": client.kyc_status, "client_risk_classification": client.risk_classification,
                 "client_credit_rating": client.internal_credit_rating},
    )
    _append_event(db, actor, txn, "APPROVAL_REQUESTED", f"{approval_type.title()} approval requested ({approval.reference})",
                  data={"approval": approval.reference, "type": approval_type})


# --- Approval decision hook (registered at import) -------------------------------------------------------------

def _on_approval_decided(db: Session, actor: Actor, approval: ApprovalRequest) -> None:
    txn = db.execute(select(Transaction).where(Transaction.id == approval.subject_id).with_for_update()).scalar_one()
    txn.updated_at = clock.now()
    _append_event(db, actor, txn, "APPROVAL_DECIDED",
                  f"{approval.approval_type.title()} approval {approval.status.lower()} by {actor.full_name} ({approval.reference})",
                  data={"approval": approval.reference, "type": approval.approval_type, "decision": approval.status,
                        "comment": approval.decision_comment, "approval_version": approval.subject_version})


def _lock_transaction(db: Session, subject_id: uuid.UUID) -> None:
    db.execute(select(Transaction.id).where(Transaction.id == subject_id).with_for_update())


workflow.register_visibility("transaction", policy.visible_ids)
workflow.register_decision_hook("transaction", _on_approval_decided)
workflow.register_subject_locker("transaction", _lock_transaction)


# --- Search ---------------------------------------------------------------------------------------------------

def search_provider(db: Session, actor: Actor, q: str, limit: int) -> list[SearchHit]:
    pat = like_pattern(q)
    rows = db.execute(
        _list_query(actor)
        .where(or_(Transaction.reference.ilike(pat), Transaction.title.ilike(pat), LegalEntity.legal_name.ilike(pat)))
        .order_by(Transaction.updated_at.desc()).limit(limit)
    ).all()
    return [
        SearchHit("transaction", str(t.id), t.reference, t.title,
                  f"{client_name} · {t.stage.replace('_', ' ').title()} · {t.currency or ''} {_fmt(t.notional)}",
                  f"/transactions/{t.reference}")
        for t, client_name, _cref, _desk, _owner in rows
    ]


def _s(v: Any) -> Any:
    return v if isinstance(v, (str, int, bool, type(None))) else str(v)


def _fmt(amount: Decimal | None) -> str:
    if amount is None:
        return "—"
    if amount >= 1_000_000_000:
        return f"{amount / 1_000_000_000:,.2f}bn"
    if amount >= 1_000_000:
        return f"{amount / 1_000_000:,.1f}m"
    return f"{amount:,.0f}"


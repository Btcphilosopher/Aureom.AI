from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal import service
from nexus.modules.deal.models import STALE_AFTER_DAYS, TERMS_EDITABLE_STAGES, Stage, Transaction
from nexus.modules.deal.schemas import (
    ClientBrief, EventOut, TransactionAmend, TransactionCreate, TransactionDetail, TransactionPage, TransactionSummary,
    TransitionOption, TransitionRequest,
)
from nexus.platform.iam import service as iam
from nexus.platform.iam.deps import require
from nexus.platform.refdata.models import Desk

router = APIRouter(prefix="/api/v1/transactions", tags=["Transaction Record"])

LIFECYCLE_PATH = ["ORIGINATION", "STRUCTURING", "PRICING", "RISK_REVIEW", "DOCUMENTATION", "EXECUTION", "LIVE",
                  "MATURED", "CLOSED"]


def _summary(t: Transaction, client_name: str, client_ref: str, desk_code: str, owner_name: str) -> TransactionSummary:
    return TransactionSummary(
        id=t.id, reference=t.reference, title=t.title, client_id=t.client_id, client_name=client_name,
        client_reference=client_ref, desk_id=t.desk_id, desk_code=desk_code, owner_id=t.owner_id, owner_name=owner_name,
        product_family=t.product_family, product_type=t.product_type, stage=t.stage, version=t.version,
        row_version=t.row_version, notional=t.notional, currency=t.currency, effective_date=t.effective_date,
        maturity_date=t.maturity_date, trade_date=t.trade_date, indicative_revenue=t.indicative_revenue,
        indicative_revenue_currency=t.indicative_revenue_currency, created_at=t.created_at, updated_at=t.updated_at,
        stage_entered_at=t.stage_entered_at, is_synthetic=t.is_synthetic,
    )


def _detail(db: Session, actor: Actor, txn: Transaction, client: LegalEntity) -> TransactionDetail:
    desk = db.get(Desk, txn.desk_id)
    owner = iam.user_names(db, {txn.owner_id}).get(txn.owner_id, "")
    base = _summary(txn, client.legal_name, client.reference, desk.code if desk else "", owner)
    stage = Stage(txn.stage)
    can_amend = stage in TERMS_EDITABLE_STAGES and (
        actor.has("transaction.structure")
        or (stage == Stage.ORIGINATION and txn.owner_id == actor.user_id and actor.has("transaction.originate"))
    )
    locked_reason = None
    if stage not in TERMS_EDITABLE_STAGES:
        locked_reason = ("Terms are locked while under approval. Reopen for restructuring to amend."
                         if stage in (Stage.RISK_REVIEW, Stage.DOCUMENTATION) else f"Terms are locked in {stage.value}.")
    events = service.history(db, txn.id)
    visited = {e.to_stage for e in events}
    if stage == Stage.CANCELLED:
        path = [s for s in LIFECYCLE_PATH if s in visited] + ["CANCELLED"]
    elif stage == Stage.TERMINATED or "TERMINATED" in visited:
        path = LIFECYCLE_PATH[: LIFECYCLE_PATH.index("LIVE") + 1] + ["TERMINATED", "CLOSED"]
    else:
        path = LIFECYCLE_PATH
    return TransactionDetail(
        **base.model_dump(), description=txn.description, terms=txn.terms, closure_reason=txn.closure_reason,
        client=ClientBrief.model_validate(client, from_attributes=True),
        events=[EventOut.model_validate(e, from_attributes=True) for e in events],
        transitions=[TransitionOption(
            target=ev.rule.target.value, label=ev.rule.label, kind=ev.rule.kind, permitted=ev.permitted, allowed=ev.allowed,
            blockers=ev.blockers, requires_reason=ev.rule.requires_reason, requires_trade_date=ev.rule.requires_trade_date,
            required_permission=ev.rule.permission,
        ) for ev in service.available_transitions(db, actor, txn, client)],
        can_amend=can_amend, terms_locked_reason=locked_reason, lifecycle=path,
    )


@router.get("", response_model=TransactionPage)
def list_transactions(
    q: str | None = Query(default=None, max_length=100),
    stage: list[str] | None = Query(default=None),
    client_id: uuid.UUID | None = None, desk_id: uuid.UUID | None = None,
    product_family: str | None = None, mine: bool = False,
    stale: bool = Query(default=False, description=f"Only pre-trade transactions idle for {STALE_AFTER_DAYS} days or more"),
    sort: str = Query(default="-updated_at", pattern=r"^-?(updated_at|created_at|notional|maturity_date|reference|stage)$"),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db), actor: Actor = Depends(require("transaction.read")),
) -> TransactionPage:
    f = service.ListFilters(q=q, stages=stage, client_id=client_id, desk_id=desk_id, product_family=product_family,
                            owner_id=actor.user_id if mine else None, stale=stale, page=page, page_size=page_size, sort=sort)
    rows, total = service.list_transactions(db, actor, f)
    return TransactionPage(items=[_summary(*r) for r in rows], total=total, page=page, page_size=page_size)


@router.get("/{reference}", response_model=TransactionDetail)
def get_transaction(reference: str, db: Session = Depends(get_db), actor: Actor = Depends(require("transaction.read"))) -> TransactionDetail:
    txn, client = service.get(db, actor, service.resolve_ref(db, reference))
    return _detail(db, actor, txn, client)


@router.post("", response_model=TransactionDetail, status_code=201, summary="Register a new enquiry (ORIGINATION)")
def create_transaction(body: TransactionCreate, db: Session = Depends(get_db),
                       actor: Actor = Depends(require("transaction.create"))) -> TransactionDetail:
    txn = service.create(db, actor, body.model_dump())
    txn, client = service.get(db, actor, txn.id)
    return _detail(db, actor, txn, client)


@router.patch("/{reference}", response_model=TransactionDetail, summary="Amend terms (versioned, optimistic locking)")
def amend_transaction(reference: str, body: TransactionAmend, db: Session = Depends(get_db),
                      actor: Actor = Depends(require("transaction.read"))) -> TransactionDetail:
    txn = service.amend_terms(db, actor, service.resolve_ref(db, reference), body.model_dump(exclude_unset=True))
    txn, client = service.get(db, actor, txn.id)
    return _detail(db, actor, txn, client)


@router.post("/{reference}/transitions", response_model=TransactionDetail, summary="Move to another lifecycle stage")
def transition(reference: str, body: TransitionRequest, db: Session = Depends(get_db),
               actor: Actor = Depends(require("transaction.read"))) -> TransactionDetail:
    txn = service.transition(db, actor, service.resolve_ref(db, reference), target=body.target,
                             expected_row_version=body.expected_row_version, reason=body.reason, trade_date=body.trade_date)
    txn, client = service.get(db, actor, txn.id)
    return _detail(db, actor, txn, client)

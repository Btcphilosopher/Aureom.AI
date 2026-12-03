"""Executive dashboard aggregates.

Every figure is computed from records the caller is entitled to see (same ABAC policies as the record APIs).
GBP equivalents use the synthetic reference FX table and are labelled as such. Panels whose source modules do
not exist yet are returned as ``unavailable`` with their delivery phase — never with placeholder numbers.

Aggregation is done in Python over the visible set, which is adequate for Phase 1 volumes. Phase 6 moves this
to an analytical projection (ClickHouse) if volumes require it.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.modules.crm import policy as client_policy
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal import policy as deal_policy
from nexus.modules.deal.models import PRE_TRADE_STAGES, STALE_AFTER_DAYS, Stage, Transaction, TransactionEvent
from nexus.platform.iam.models import User
from nexus.platform.refdata import service as refdata
from nexus.platform.refdata.models import Desk
from nexus.platform.workflow import service as workflow
from nexus.platform.workflow.models import ApprovalRequest

PIPELINE_STAGES = [s.value for s in PRE_TRADE_STAGES]
STAGE_ORDER = [s.value for s in Stage]


def _d(x: Decimal | None) -> str | None:
    return None if x is None else str(x.quantize(Decimal("0.01")))


def executive(db: Session, actor: Actor) -> dict[str, Any]:
    now, today = clock.now(), clock.today()
    rates = refdata.gbp_rates(db)

    rows = db.execute(
        select(Transaction, LegalEntity, Desk.code, User.full_name)
        .join(LegalEntity, LegalEntity.id == Transaction.client_id)
        .join(Desk, Desk.id == Transaction.desk_id)
        .join(User, User.id == Transaction.owner_id)
        .where(deal_policy.visible_condition(actor))
    ).all()

    by_stage: dict[str, dict[str, Any]] = {s: {"stage": s, "count": 0, "notional_gbp": Decimal(0)} for s in STAGE_ORDER}
    by_family: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "pipeline_gbp": Decimal(0), "live_gbp": Decimal(0)})
    by_desk: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "pipeline_gbp": Decimal(0), "live_gbp": Decimal(0)})
    by_currency: dict[str, Decimal] = defaultdict(Decimal)
    months = _last_months(today, 12)
    monthly = {m: {"month": m.strftime("%Y-%m"), "originated": 0, "executed": 0, "executed_gbp": Decimal(0)} for m in months}

    pipeline_gbp = live_gbp = pipeline_rev = live_rev = Decimal(0)
    pipeline_n = live_n = unconverted = 0
    live_clients: set = set()
    maturities: list[dict[str, Any]] = []
    stale: list[Transaction] = []
    past_maturity: list[Transaction] = []
    awaiting_execution: list[Transaction] = []

    for txn, client, desk_code, owner_name in rows:
        gbp = rates.to_gbp(txn.notional, txn.currency)
        if txn.notional is not None and gbp is None:
            unconverted += 1
        gbp = gbp or Decimal(0)
        rev = rates.to_gbp(txn.indicative_revenue, txn.indicative_revenue_currency) or Decimal(0)
        bucket = by_stage[txn.stage]
        bucket["count"] += 1
        bucket["notional_gbp"] += gbp

        m = txn.created_at.date().replace(day=1)
        if m in monthly:
            monthly[m]["originated"] += 1
        if txn.trade_date and (tm := txn.trade_date.replace(day=1)) in monthly:
            monthly[tm]["executed"] += 1
            monthly[tm]["executed_gbp"] += gbp

        if txn.stage in PIPELINE_STAGES:
            pipeline_n += 1
            pipeline_gbp += gbp
            pipeline_rev += rev
            by_family[txn.product_family]["count"] += 1
            by_family[txn.product_family]["pipeline_gbp"] += gbp
            by_desk[desk_code]["count"] += 1
            by_desk[desk_code]["pipeline_gbp"] += gbp
            if (now - txn.updated_at).days >= STALE_AFTER_DAYS:
                stale.append(txn)
            if txn.stage == Stage.EXECUTION.value:
                awaiting_execution.append(txn)
        elif txn.stage == Stage.LIVE.value:
            live_n += 1
            live_gbp += gbp
            live_rev += rev
            live_clients.add(client.id)
            by_family[txn.product_family]["count"] += 1
            by_family[txn.product_family]["live_gbp"] += gbp
            by_desk[desk_code]["count"] += 1
            by_desk[desk_code]["live_gbp"] += gbp
            if txn.currency:
                by_currency[txn.currency] += gbp
            if txn.maturity_date and txn.maturity_date < today:
                past_maturity.append(txn)
            elif txn.maturity_date and txn.maturity_date <= today + timedelta(days=180):
                maturities.append({
                    "reference": txn.reference, "title": txn.title, "client": client.legal_name,
                    "maturity_date": txn.maturity_date.isoformat(), "days": (txn.maturity_date - today).days,
                    "notional": _d(txn.notional), "currency": txn.currency, "notional_gbp": _d(gbp),
                })

    # Approvals
    approvals = workflow.list_visible(db, actor, status="PENDING", limit=500)
    actionable = {a.id for a in workflow.list_visible(db, actor, actionable_only=True, limit=500)}
    overdue = [a for a in approvals if a.due_by and a.due_by < now]
    queue = [{
        "id": str(a.id), "reference": a.reference, "approval_type": a.approval_type, "subject_ref": a.subject_ref,
        "summary": a.summary, "requested_at": a.requested_at.isoformat(), "age_hours": int((now - a.requested_at).total_seconds() // 3600),
        "overdue": bool(a.due_by and a.due_by < now), "actionable": a.id in actionable,
    } for a in approvals[:12]]

    rejected = db.execute(
        select(ApprovalRequest, Transaction.reference)
        .join(Transaction, and_(Transaction.id == ApprovalRequest.subject_id,
                                Transaction.version == ApprovalRequest.subject_version))
        .where(ApprovalRequest.status == "REJECTED",
               Transaction.stage.in_([Stage.RISK_REVIEW.value, Stage.DOCUMENTATION.value]),
               Transaction.id.in_(deal_policy.visible_ids(actor)))
    ).all()

    # Clients
    client_rows = db.execute(select(LegalEntity).where(client_policy.visible_condition(actor))).scalars().all() \
        if actor.has("client.read") else []
    kyc_due = [c for c in client_rows if c.status == "ACTIVE" and c.kyc_status == "APPROVED"
               and c.kyc_review_due and c.kyc_review_due <= today + timedelta(days=30)]
    expired_with_live = [c for c in client_rows if c.kyc_status == "EXPIRED" and c.id in live_clients]

    alerts: list[dict[str, Any]] = []

    def alert(severity: str, code: str, title: str, detail: str, link: str | None = None) -> None:
        alerts.append({"severity": severity, "code": code, "title": title, "detail": detail, "link": link})

    for c in expired_with_live:
        alert("CRITICAL", "KYC_EXPIRED_LIVE", f"KYC expired with live trades: {c.legal_name}",
              "Client has live transactions but its KYC has expired.", f"/clients/{c.reference}")
    if overdue:
        alert("WARNING", "APPROVALS_OVERDUE", f"{len(overdue)} approval(s) past {get_settings().approval_sla_hours}h SLA",
              ", ".join(a.reference for a in overdue[:5]) + (" …" if len(overdue) > 5 else ""), "/approvals?status=PENDING")
    for a, ref in rejected:
        alert("WARNING", "APPROVAL_REJECTED", f"{a.approval_type.title()} approval rejected on {ref}",
              (a.decision_comment or "")[:160], f"/transactions/{ref}")
    for t in past_maturity:
        alert("WARNING", "PAST_MATURITY", f"{t.reference} past maturity, still LIVE",
              f"Matured {t.maturity_date.isoformat() if t.maturity_date else ''}; awaiting maturity processing.", f"/transactions/{t.reference}")
    for c in kyc_due:
        overdue_kyc = c.kyc_review_due < today
        alert("CRITICAL" if overdue_kyc else "INFO", "KYC_REVIEW_DUE",
              f"KYC review {'overdue' if overdue_kyc else 'due'}: {c.legal_name}",
              f"Periodic review date {c.kyc_review_due.isoformat()}", f"/clients/{c.reference}")
    for t in awaiting_execution:
        alert("INFO", "AWAITING_EXECUTION", f"{t.reference} released for execution", t.title, f"/transactions/{t.reference}")
    if stale:
        alert("INFO", "STALE_PIPELINE", f"{len(stale)} pre-trade transaction(s) idle ≥ {STALE_AFTER_DAYS} days",
              ", ".join(t.reference for t in stale[:5]) + (" …" if len(stale) > 5 else ""), "/transactions?stale=1")
    if unconverted:
        alert("WARNING", "FX_RATE_MISSING", f"{unconverted} transaction(s) excluded from GBP totals",
              "No reference FX rate for their currency.")
    severity_rank = {"CRITICAL": 0, "WARNING": 1, "ACTION": 2, "INFO": 3}
    alerts.sort(key=lambda a: severity_rank[a["severity"]])

    # Recent activity
    activity = db.execute(
        select(TransactionEvent, Transaction.reference, Transaction.title)
        .join(Transaction, Transaction.id == TransactionEvent.transaction_id)
        .where(Transaction.id.in_(deal_policy.visible_ids(actor)))
        .order_by(TransactionEvent.occurred_at.desc(), TransactionEvent.id.desc()).limit(15)
    ).all()

    maturities.sort(key=lambda m: m["maturity_date"])

    return {
        "as_of": now.isoformat(),
        "data_mode": get_settings().data_mode,
        "fx_reference": {"as_of": rates.as_of.isoformat() if rates.as_of else None, "source": rates.source,
                         "note": "GBP equivalents use synthetic reference rates; not market data."},
        "kpis": {
            "pipeline_count": pipeline_n,
            "pipeline_notional_gbp": _d(pipeline_gbp),
            "live_count": live_n,
            "live_notional_gbp": _d(live_gbp),
            "active_counterparties": len(live_clients),
            "clients_total": len(client_rows),
            "clients_active": sum(1 for c in client_rows if c.status == "ACTIVE"),
            "clients_onboarding": sum(1 for c in client_rows if c.status in ("PROSPECT", "ONBOARDING")),
            "pending_approvals": len(approvals),
            "my_actionable_approvals": len(actionable),
            "overdue_approvals": len(overdue),
            "estimated_pipeline_revenue_gbp": _d(pipeline_rev),
            "estimated_live_revenue_gbp": _d(live_rev),
        },
        "revenue_note": "Indicative revenue estimates entered at origination. Not realised or accounting P&L.",
        "pipeline_by_stage": [{**v, "notional_gbp": _d(v["notional_gbp"])} for v in by_stage.values()],
        "by_product_family": sorted(
            [{"product_family": k, "count": v["count"], "pipeline_gbp": _d(v["pipeline_gbp"]), "live_gbp": _d(v["live_gbp"])}
             for k, v in by_family.items()], key=lambda x: -(Decimal(x["pipeline_gbp"]) + Decimal(x["live_gbp"]))),
        "by_desk": sorted(
            [{"desk": k, "count": v["count"], "pipeline_gbp": _d(v["pipeline_gbp"]), "live_gbp": _d(v["live_gbp"])}
             for k, v in by_desk.items()], key=lambda x: x["desk"]),
        "live_by_currency": sorted([{"currency": k, "notional_gbp": _d(v)} for k, v in by_currency.items()],
                                   key=lambda x: -Decimal(x["notional_gbp"])),
        "monthly": [{**v, "executed_gbp": _d(v["executed_gbp"])} for v in monthly.values()],
        "upcoming_maturities": maturities[:10],
        "approval_queue": queue,
        "approvals_by_type": workflow.pending_counts(db, actor),
        "alerts": alerts,
        "recent_activity": [{
            "reference": ref, "title": title, "event_type": e.event_type, "summary": e.summary, "actor": e.actor_name,
            "occurred_at": e.occurred_at.isoformat(), "to_stage": e.to_stage,
        } for e, ref, title in activity],
        "unavailable": [
            {"panel": "Outstanding contractual obligations", "phase": 4, "module": "Obligations Manager"},
            {"panel": "Upcoming settlements", "phase": 5, "module": "Payments & Settlement"},
            {"panel": "Portfolio valuation (mark-to-model)", "phase": 3, "module": "Pricing Engine"},
            {"panel": "Market & counterparty risk exposure", "phase": 3, "module": "Risk Analytics"},
        ],
    }


def _last_months(today: date, n: int) -> list[date]:
    """First day of each of the last ``n`` calendar months, oldest first, including the current month."""
    out = []
    y, m = today.year, today.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]

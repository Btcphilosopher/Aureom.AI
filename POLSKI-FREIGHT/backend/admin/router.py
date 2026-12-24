"""Platform administration: fees, revenue, tax rules, audit trail and reports."""

import csv
import datetime as dt
import io
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from backend.core.db import now
from backend.core.deps import Db, Me, Principal, audit, require
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    AccountType,
    AuditLog,
    CargoListing,
    Company,
    FeeRule,
    FreightContract,
    Invoice,
    MarketplaceFee,
    Notification,
    RevenueStream,
    Shipment,
    TaxRule,
)
from backend.core.money import Fx
from backend.core.schemas import Currency, In, Num, Out, Page
from backend.finance.fees import charge

router = APIRouter(tags=["administration"])
Admin = require("platform:admin")


class RuleIn(In):
    stream: RevenueStream
    account_type: AccountType | None = None
    category: Literal["domestic", "international"] | None = None
    percent: Decimal = Field(Decimal(0), ge=0, le=50)
    flat_amount: Decimal = Field(Decimal(0), ge=0)
    currency: Currency = "EUR"


class RuleOut(Out):
    id: uuid.UUID
    stream: str
    account_type: str | None
    category: str | None
    percent: Num
    flat_amount: Num
    currency: str


@router.get("/admin/fee-rules")
def fee_rules(db: Db, _: Principal = Admin) -> list[RuleOut]:
    return db.scalars(select(FeeRule).order_by(FeeRule.stream, FeeRule.account_type, FeeRule.category))


@router.put("/admin/fee-rules")
def set_fee_rule(body: RuleIn, db: Db, me: Principal = Admin) -> RuleOut:
    """Creates or replaces the rule for a stream, account type and category. Existing fees keep their rate."""
    rule = db.scalar(
        select(FeeRule).where(
            FeeRule.stream == body.stream,
            FeeRule.account_type.is_not_distinct_from(body.account_type),
            FeeRule.category.is_not_distinct_from(body.category),
        )
    )
    if rule is None:
        rule = FeeRule(stream=body.stream, account_type=body.account_type, category=body.category)
        db.add(rule)
    rule.percent, rule.flat_amount, rule.currency = body.percent, body.flat_amount, body.currency
    db.flush()
    audit(db, me, "fee_rule.set", "fee_rule", rule.id, **body.model_dump(mode="json"))
    return rule


@router.delete("/admin/fee-rules/{rule_id}", status_code=204)
def delete_fee_rule(rule_id: uuid.UUID, db: Db, me: Principal = Admin) -> None:
    rule = db.get(FeeRule, rule_id)
    if rule is None:
        raise not_found()
    audit(db, me, "fee_rule.deleted", "fee_rule", rule_id, stream=rule.stream)
    db.delete(rule)


class ChargeIn(In):
    company_id: uuid.UUID
    stream: RevenueStream


@router.post("/admin/charges", status_code=201)
def charge_company(body: ChargeIn, db: Db, me: Principal = Admin) -> dict[str, Any]:
    """Books one period of a subscription or service from the price list."""
    company = db.get(Company, body.company_id)
    if company is None or body.stream == RevenueStream.booking_commission:
        raise not_found()
    fee = charge(db, body.stream, company)
    if fee is None:
        raise ApiError(409, "conflict", "no_price")
    db.flush()
    audit(db, me, "fee.charged", "company", company.id, stream=body.stream, amount=fee.amount)
    return {"id": fee.id, "amount": float(fee.amount), "currency": fee.currency}


class Revenue(BaseModel):
    currency: str
    earned: dict[str, Num]
    accrued: Num
    earned_total: Num
    contract_volume: Num
    effective_rate: float | None
    monthly: list[dict[str, Any]]


@router.get("/admin/revenue")
def revenue(
    db: Db, _: Principal = Admin, days: Annotated[int, Query(ge=1, le=1100)] = 365, currency: Currency = "EUR"
) -> Revenue:
    fx, since = Fx(db), now() - dt.timedelta(days=days)
    fees = db.scalars(select(MarketplaceFee).where(MarketplaceFee.created_at >= since, ~MarketplaceFee.reversed)).all()
    earned: dict[str, Decimal] = {}
    monthly: dict[str, Decimal] = {}
    accrued = Decimal(0)
    for f in fees:
        amount = fx.convert(f.amount, f.currency, currency)
        if f.earned_on is None:
            accrued += amount
            continue
        earned[f.stream] = earned.get(f.stream, Decimal(0)) + amount
        month = f"{f.earned_on:%Y-%m}"
        monthly[month] = monthly.get(month, Decimal(0)) + amount
    commissions = [f for f in fees if f.stream == RevenueStream.booking_commission]
    volume = sum((fx.convert(f.base_amount, f.currency, currency) for f in commissions), Decimal(0))
    commission = sum((fx.convert(f.amount, f.currency, currency) for f in commissions), Decimal(0))
    return Revenue(
        currency=currency,
        earned=earned,
        accrued=accrued,
        earned_total=sum(earned.values(), Decimal(0)),
        contract_volume=volume,
        effective_rate=round(float(commission / volume), 4) if volume else None,
        monthly=[{"month": m, "amount": float(a)} for m, a in sorted(monthly.items())],
    )


class TaxRuleOut(Out):
    code: str
    rate: Num
    note_pl: str
    note_en: str


class TaxRuleIn(In):
    rate: Decimal = Field(ge=0, le=100)
    note_pl: str = Field(min_length=3, max_length=300)
    note_en: str = Field(min_length=3, max_length=300)


@router.get("/tax-rules")
def tax_rules(db: Db, _: Me) -> list[TaxRuleOut]:
    return db.scalars(select(TaxRule).order_by(TaxRule.code))


@router.put("/admin/tax-rules/{code}")
def set_tax_rule(code: str, body: TaxRuleIn, db: Db, me: Principal = Admin) -> TaxRuleOut:
    rule = db.scalar(select(TaxRule).where(TaxRule.code == code)) or TaxRule(code=code[:32])
    rule.rate, rule.note_pl, rule.note_en = body.rate, body.note_pl, body.note_en
    db.add(rule)
    db.flush()
    audit(db, me, "tax_rule.set", "tax_rule", rule.id, code=code, rate=body.rate)
    return rule


class AuditOut(Out):
    created_at: dt.datetime
    user_id: uuid.UUID | None
    company_id: uuid.UUID | None
    action: str
    entity: str
    entity_id: str
    data: dict


@router.get("/audit")
def audit_trail(
    db: Db,
    page: Annotated[Page, Depends()],
    me: Principal = require("platform:admin", "company:write"),
    action: str | None = None,
    entity_id: str | None = None,
) -> list[AuditOut]:
    """The platform sees everything; a company's managers see what their own people did."""
    query = select(AuditLog)
    if not me.is_admin:
        query = query.where(AuditLog.company_id == me.company.id)
    if action:
        query = query.where(AuditLog.action.startswith(action, autoescape=True))
    if entity_id:
        query = query.where(AuditLog.entity_id == entity_id)
    return db.scalars(query.order_by(AuditLog.created_at.desc()).limit(page.limit).offset(page.offset))


REPORTS = {
    "contracts": (["reference", "price", "currency", "basis", "created_at"], FreightContract),
    "shipments": (
        ["reference", "status", "scheduled_collection", "scheduled_delivery", "collected_at", "delivered_at"],
        Shipment,
    ),
    "listings": (["reference", "status", "weight_kg", "price", "currency", "distance_km", "collect_at"], CargoListing),
    "invoices": (["number", "status", "net", "vat", "gross", "paid", "currency", "due_on"], Invoice),
    "fees": (["stream", "base_amount", "percent", "amount", "currency", "earned_on", "reversed"], MarketplaceFee),
}


@router.get("/admin/reports/{name}")
def report(
    name: Literal["contracts", "shipments", "listings", "invoices", "fees"], db: Db, me: Principal = Admin
) -> Response:
    columns, model = REPORTS[name]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    for row in db.execute(select(*(getattr(model, c) for c in columns)).order_by(model.created_at)):
        writer.writerow(row)
    audit(db, me, "report.exported", "report", name)
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


class NotificationOut(Out):
    id: uuid.UUID
    code: str
    data: dict
    created_at: dt.datetime
    read_at: dt.datetime | None


@router.get("/notifications", tags=["notifications"])
def notifications(db: Db, me: Me, unread: bool = False) -> list[NotificationOut]:
    query = select(Notification).where(Notification.company_id == me.company.id)
    if unread:
        query = query.where(Notification.read_at.is_(None))
    return db.scalars(query.order_by(Notification.created_at.desc()).limit(100))


@router.post("/notifications/read", status_code=204, tags=["notifications"])
def mark_read(db: Db, me: Me) -> None:
    db.query(Notification).where(Notification.company_id == me.company.id, Notification.read_at.is_(None)).update(
        {"read_at": func.now()}
    )

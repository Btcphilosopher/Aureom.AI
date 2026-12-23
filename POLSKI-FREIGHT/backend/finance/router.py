"""Freight finance: invoices, payments, reconciliation, expenses, VAT and shipment profitability."""

import csv
import datetime as dt
import io
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Header, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.deps import Db, Principal, audit, notify, require
from backend.core.errors import ApiError, not_found
from backend.core.models import (
    Company,
    Expense,
    ExpenseCategory,
    FreightContract,
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    MarketplaceFee,
    Payment,
    PaymentStatus,
    Shipment,
    ShipmentStatus,
    Shipper,
    TaxRule,
    Vehicle,
)
from backend.core.money import Fx, cents
from backend.core.schemas import CompanyRef, Currency, In, Num, Out, Page
from backend.core.security import valid_signature
from backend.freight.contracts import credit_exposure
from backend.integrations import registry
from backend.shipments.router import EU, get_visible

router = APIRouter(prefix="/finance", tags=["finance"])
OPEN = (InvoiceStatus.issued, InvoiceStatus.partially_paid)


class LineIn(In):
    description: str = Field(min_length=2, max_length=300)
    net: Decimal = Field(gt=0, le=10_000_000)


class InvoiceIn(In):
    """For a carrier's own shipment only `shipment_id` is needed; the contract supplies the rest."""

    shipment_id: uuid.UUID | None = None
    recipient_id: uuid.UUID | None = None
    lines: list[LineIn] = Field([], max_length=50)
    currency: Currency | None = None
    payment_terms_days: int | None = Field(None, ge=0, le=120)
    # Overrides the suggested VAT treatment.
    tax_code: str | None = None


class LineOut(Out):
    description: str
    net: Num
    vat_rate: Num
    vat: Num


class InvoiceOut(Out):
    id: uuid.UUID
    number: str
    issuer: CompanyRef
    recipient: CompanyRef
    shipment_id: uuid.UUID | None
    issued_on: dt.date
    service_date: dt.date
    due_on: dt.date
    currency: str
    net: Num
    vat: Num
    gross: Num
    paid: Num
    outstanding: Num = Decimal(0)
    tax_code: str
    status: str
    overdue: bool = False
    factoring_ref: str | None
    lines: list[LineOut]


def _present(i: Invoice) -> InvoiceOut:
    out = InvoiceOut.model_validate(i)
    out.outstanding = Decimal(0) if i.status == InvoiceStatus.cancelled else i.gross - i.paid
    out.overdue = i.status in OPEN and i.due_on < dt.date.today()
    return out


def suggested_tax_code(issuer: Company, recipient: Company) -> str:
    """A starting point only; the rule table states that a tax adviser must confirm it."""
    if issuer.country == recipient.country:
        return f"{issuer.country}_STANDARD"
    return "EU_REVERSE_CHARGE" if {issuer.country, recipient.country} <= EU else "NON_EU"


@router.post("/invoices", status_code=201)
def issue_invoice(body: InvoiceIn, db: Db, me: Principal = require("finance:write", verified=True)) -> InvoiceOut:
    shipment = get_visible(db, body.shipment_id, me) if body.shipment_id else None
    recipient_id, currency, terms, lines = body.recipient_id, body.currency, body.payment_terms_days, body.lines
    if shipment and shipment.carrier_id == me.company.id and recipient_id in (None, shipment.customer_id):
        if shipment.status not in (
            ShipmentStatus.delivered,
            ShipmentStatus.awaiting_documentation,
            ShipmentStatus.completed,
        ):
            raise ApiError(409, "invalid_transition", {"from": shipment.status})
        contract, listing = shipment.contract, shipment.listing
        # The carrier may only bill what was agreed.
        recipient_id, currency, terms = shipment.customer_id, contract.currency, contract.payment_terms_days
        lines = [
            LineIn(
                description=f"Usługa transportowa / Transport service {listing.origin.name_pl} – {listing.destination.name_pl}, "
                f"{shipment.reference}",
                net=contract.price,
            )
        ]
    recipient = db.get(Company, recipient_id) if recipient_id else None
    if recipient is None or recipient.id == me.company.id or not lines:
        raise ApiError(422, "validation_error", "recipient_id" if lines else "lines")
    code = body.tax_code or suggested_tax_code(me.company, recipient)
    rule = db.scalar(select(TaxRule).where(TaxRule.code == code))
    if rule is None:
        raise ApiError(422, "validation_error", {"tax_code": code})
    # The company row is locked so that numbers run without gaps or duplicates.
    db.scalar(select(Company.id).where(Company.id == me.company.id).with_for_update())
    today = dt.date.today()
    prefix = f"FV/{today:%Y/%m}/"
    count = db.scalar(
        select(func.count())
        .select_from(Invoice)
        .where(Invoice.issuer_id == me.company.id, Invoice.number.startswith(prefix))
    )
    rows = [
        InvoiceLine(description=x.description, net=x.net, vat_rate=rule.rate, vat=cents(x.net * rule.rate / 100))
        for x in lines
    ]
    net, vat = sum(r.net for r in rows), sum(r.vat for r in rows)
    invoice = Invoice(
        number=f"{prefix}{count + 1:04d}",
        issuer_id=me.company.id,
        recipient_id=recipient.id,
        shipment_id=body.shipment_id,
        issued_on=today,
        service_date=shipment.delivered_at.date() if shipment and shipment.delivered_at else today,
        due_on=today + dt.timedelta(days=30 if terms is None else terms),
        currency=currency or me.company.currency,
        net=net,
        vat=vat,
        gross=net + vat,
        tax_code=code,
        lines=rows,
    )
    try:
        with db.begin_nested():
            db.add(invoice)
    except IntegrityError:
        raise ApiError(409, "already_invoiced") from None
    db.refresh(invoice)
    audit(
        db,
        me,
        "invoice.issued",
        "invoice",
        invoice.id,
        number=invoice.number,
        gross=invoice.gross,
        currency=invoice.currency,
    )
    notify(db, recipient.id, "invoice_received", number=invoice.number, gross=invoice.gross, currency=invoice.currency)
    return _present(invoice)


@router.get("/invoices")
def invoices(
    db: Db,
    page: Annotated[Page, Depends()],
    me: Principal = require("finance:read"),
    direction: Literal["issued", "received", "all"] = "all",
    open_only: bool = False,
) -> list[InvoiceOut]:
    query = select(Invoice)
    if not me.is_admin:
        sides = {
            "issued": [Invoice.issuer_id],
            "received": [Invoice.recipient_id],
            "all": [Invoice.issuer_id, Invoice.recipient_id],
        }[direction]
        query = query.where(or_(*(side == me.company.id for side in sides)))
    if open_only:
        query = query.where(Invoice.status.in_(OPEN))
    return [
        _present(i)
        for i in db.scalars(
            query.order_by(Invoice.issued_on.desc(), Invoice.number.desc()).limit(page.limit).offset(page.offset)
        )
    ]


def _issued(db: Session, invoice_id: uuid.UUID, me: Principal) -> Invoice:
    row = db.scalar(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.issuer_id == me.company.id).with_for_update(of=Invoice)
    )
    if row is None:
        raise not_found()
    return row


@router.post("/invoices/{invoice_id}/cancel")
def cancel_invoice(invoice_id: uuid.UUID, db: Db, me: Principal = require("finance:write")) -> InvoiceOut:
    row = _issued(db, invoice_id, me)
    if row.status != InvoiceStatus.issued:
        raise ApiError(409, "conflict")
    row.status = InvoiceStatus.cancelled
    audit(db, me, "invoice.cancelled", "invoice", row.id, number=row.number)
    return _present(row)


@router.post("/invoices/{invoice_id}/factoring")
def request_factoring(invoice_id: uuid.UUID, db: Db, me: Principal = require("finance:write")) -> registry.Receipt:
    row = _issued(db, invoice_id, me)
    if row.status not in OPEN:
        raise ApiError(409, "conflict")
    receipt = registry.factoring.offer(row.number, row.gross - row.paid, row.currency)
    row.factoring_ref = receipt.reference
    audit(
        db,
        me,
        "invoice.factoring_requested",
        "invoice",
        row.id,
        reference=receipt.reference,
        simulated=receipt.simulated,
    )
    return receipt


@router.post("/invoices/{invoice_id}/payment-request")
def request_payment(invoice_id: uuid.UUID, db: Db, me: Principal = require("finance:write")) -> registry.Receipt:
    row = _issued(db, invoice_id, me)
    if row.status not in OPEN:
        raise ApiError(409, "conflict")
    receipt = registry.payments.request_payment(row.number, row.gross - row.paid, row.currency)
    audit(
        db, me, "invoice.payment_requested", "invoice", row.id, reference=receipt.reference, simulated=receipt.simulated
    )
    return receipt


# ---------------------------------------------------------------- payments


class PaymentIn(In):
    invoice_id: uuid.UUID
    amount: Decimal = Field(gt=0, le=10_000_000, decimal_places=2)
    received_on: dt.date
    # Bank transaction id; repeating it does not book the money twice.
    external_ref: str = Field(min_length=3, max_length=80)
    title: str | None = Field(None, max_length=300)


class PaymentOut(Out):
    id: uuid.UUID
    invoice_id: uuid.UUID | None
    amount: Num
    currency: str
    received_on: dt.date
    title: str | None
    external_ref: str
    source: str
    status: str


def allocate(db: Session, payment: Payment, invoice: Invoice) -> None:
    """`invoice` must be locked by the caller."""
    if invoice.status not in OPEN or invoice.currency != payment.currency:
        raise ApiError(409, "conflict")
    if payment.amount > invoice.gross - invoice.paid:
        raise ApiError(409, "overpayment", {"outstanding": float(invoice.gross - invoice.paid)})
    invoice.paid += payment.amount
    invoice.status = InvoiceStatus.paid if invoice.paid == invoice.gross else InvoiceStatus.partially_paid
    payment.invoice_id, payment.status = invoice.id, PaymentStatus.matched


def _book(db: Session, payment: Payment) -> bool:
    try:
        with db.begin_nested():
            db.add(payment)
        return True
    except IntegrityError:
        return False


@router.post("/payments", status_code=201)
def record_payment(body: PaymentIn, db: Db, me: Principal = require("finance:write")) -> PaymentOut:
    invoice = _issued(db, body.invoice_id, me)
    payment = Payment(
        company_id=me.company.id,
        amount=body.amount,
        currency=invoice.currency,
        received_on=body.received_on,
        external_ref=body.external_ref,
        title=body.title,
    )
    allocate(db, payment, invoice)
    if not _book(db, payment):
        raise ApiError(409, "conflict", "external_ref")
    audit(
        db,
        me,
        "payment.recorded",
        "invoice",
        invoice.id,
        amount=body.amount,
        currency=invoice.currency,
        ref=body.external_ref,
    )
    return payment


@router.get("/payments")
def payments(
    db: Db,
    page: Annotated[Page, Depends()],
    me: Principal = require("finance:read"),
    status: PaymentStatus | None = None,
) -> list[PaymentOut]:
    query = select(Payment).where(Payment.company_id == me.company.id)
    if status:
        query = query.where(Payment.status == status)
    return db.scalars(
        query.order_by(Payment.received_on.desc(), Payment.created_at.desc()).limit(page.limit).offset(page.offset)
    )


class Reconciliation(BaseModel):
    imported: int
    duplicates: int
    matched: int
    unmatched: int
    errors: list[str]


@router.post("/statements")
def import_statement(
    db: Db, file: Annotated[UploadFile, File()], me: Principal = require("finance:write")
) -> Reconciliation:
    """Bank statement as CSV with columns date, amount, currency, title, reference.

    A credit is matched when its title contains the number of an open invoice in the same
    currency and does not exceed what is owed. Everything else waits for a person.
    """
    content = file.file.read(settings().max_upload_bytes + 1)
    if len(content) > settings().max_upload_bytes:
        raise ApiError(413, "file_too_large")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ApiError(422, "validation_error", "encoding") from None
    delimiter = ";" if ";" in text.partition("\n")[0] else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not {"date", "amount", "currency", "title", "reference"} <= set(reader.fieldnames or []):
        raise ApiError(422, "validation_error", "columns")
    open_invoices = {
        i.number: i
        for i in db.scalars(
            select(Invoice)
            .where(Invoice.issuer_id == me.company.id, Invoice.status.in_(OPEN))
            .with_for_update(of=Invoice)
        )
    }
    result = Reconciliation(imported=0, duplicates=0, matched=0, unmatched=0, errors=[])
    for number, line in enumerate(reader, 2):
        try:
            amount = Decimal(line["amount"].replace(" ", "").replace("\u00a0", "").replace(",", ".")).quantize(
                Decimal("0.01")
            )
            day = dt.date.fromisoformat(line["date"].strip())
            currency, title, ref = (
                line["currency"].strip().upper(),
                line["title"].strip()[:300],
                line["reference"].strip()[:80],
            )
        except (InvalidOperation, ValueError, AttributeError):
            result.errors.append(f"{number}: unreadable")
            continue
        if amount <= 0:
            continue  # outgoing money
        if not ref or currency not in ("PLN", "EUR", "GBP", "USD", "CZK", "SEK"):
            result.errors.append(f"{number}: reference or currency")
            continue
        payment = Payment(
            company_id=me.company.id,
            amount=amount,
            currency=currency,
            received_on=day,
            title=title,
            external_ref=ref,
            source="statement",
        )
        if not _book(db, payment):
            result.duplicates += 1
            continue
        result.imported += 1
        found = next(
            (open_invoices[n] for n in re.findall(r"FV/\d{4}/\d{2}/\d{4,}", title) if n in open_invoices), None
        )
        try:
            if found is None:
                raise ApiError(409, "conflict")
            allocate(db, payment, found)
            result.matched += 1
        except ApiError:
            result.unmatched += 1
    audit(db, me, "statement.imported", "company", me.company.id, **result.model_dump(exclude={"errors"}))
    return result


class MatchIn(In):
    invoice_id: uuid.UUID


@router.post("/payments/{payment_id}/match")
def match_payment(payment_id: uuid.UUID, body: MatchIn, db: Db, me: Principal = require("finance:write")) -> PaymentOut:
    invoice = _issued(db, body.invoice_id, me)
    payment = db.scalar(
        select(Payment).where(Payment.id == payment_id, Payment.company_id == me.company.id).with_for_update()
    )
    if payment is None:
        raise not_found()
    if payment.status == PaymentStatus.matched:
        raise ApiError(409, "conflict")
    allocate(db, payment, invoice)
    audit(db, me, "payment.matched", "invoice", invoice.id, payment=payment.id)
    return payment


class ProviderNotice(BaseModel):
    invoice_id: uuid.UUID
    amount: Decimal = Field(gt=0, decimal_places=2)
    currency: Currency
    transaction_id: str = Field(min_length=3, max_length=80)
    received_on: dt.date


@router.post("/provider-webhook", tags=["integrations"])
async def provider_webhook(request: Request, db: Db, x_signature: Annotated[str, Header()]) -> dict[str, str]:
    """Signed payment notices from an authorised payment provider. Safe to deliver more than once."""
    body = await request.body()
    if not valid_signature(settings().payment_webhook_secret, body, x_signature):
        raise ApiError(401, "bad_signature")
    try:
        notice = ProviderNotice.model_validate_json(body)
    except ValidationError:
        raise ApiError(422, "validation_error") from None

    def book() -> str:
        invoice = db.scalar(select(Invoice).where(Invoice.id == notice.invoice_id).with_for_update(of=Invoice))
        if invoice is None:
            raise not_found()
        payment = Payment(
            company_id=invoice.issuer_id,
            amount=notice.amount,
            currency=notice.currency,
            received_on=notice.received_on,
            external_ref=notice.transaction_id,
            source="provider",
            title=invoice.number,
        )
        if not _book(db, payment):
            return "duplicate"
        try:
            allocate(db, payment, invoice)
        except ApiError:
            return "unmatched"  # the money is on record and waits for a person
        return "matched"

    return {"result": await run_in_threadpool(book)}


# ---------------------------------------------------------------- overview


class Bucket(BaseModel):
    not_due: Num
    days_1_30: Num
    days_31_60: Num
    over_60: Num
    total: Num
    count: int


class Overview(BaseModel):
    currency: str
    receivable: Bucket
    payable: Bucket
    revenue: Num
    expenses: dict[str, Num]
    expenses_total: Num
    gross_contribution: Num
    unmatched_payments: int
    credit_limit: Num | None
    credit_used: Num | None
    credit_currency: str | None
    period_days: int


def _ageing(rows: list[Invoice], fx: Fx, currency: str) -> Bucket:
    amounts, today = [Decimal(0)] * 4, dt.date.today()
    for i in rows:
        late = (today - i.due_on).days
        amounts[0 if late <= 0 else 1 if late <= 30 else 2 if late <= 60 else 3] += fx.convert(
            i.gross - i.paid, i.currency, currency
        )
    return Bucket(
        not_due=amounts[0],
        days_1_30=amounts[1],
        days_31_60=amounts[2],
        over_60=amounts[3],
        total=sum(amounts),
        count=len(rows),
    )


@router.get("/overview")
def overview(
    db: Db,
    me: Principal = require("finance:read"),
    days: Annotated[int, Query(ge=1, le=730)] = 90,
    currency: Currency | None = None,
) -> Overview:
    currency, fx, since = currency or me.company.currency, Fx(db), dt.date.today() - dt.timedelta(days=days)
    due = list(
        db.scalars(
            select(Invoice).where(
                Invoice.status.in_(OPEN), or_(Invoice.issuer_id == me.company.id, Invoice.recipient_id == me.company.id)
            )
        )
    )
    earned = db.execute(
        select(Invoice.currency, func.sum(Invoice.net))
        .where(
            Invoice.issuer_id == me.company.id, Invoice.status != InvoiceStatus.cancelled, Invoice.issued_on >= since
        )
        .group_by(Invoice.currency)
    )
    spent: dict[str, Decimal] = {}
    for category, cur, total in db.execute(
        select(Expense.category, Expense.currency, func.sum(Expense.amount))
        .where(Expense.company_id == me.company.id, Expense.incurred_on >= since)
        .group_by(Expense.category, Expense.currency)
    ):
        spent[category] = spent.get(category, Decimal(0)) + fx.convert(total, cur, currency)
    carriers = db.execute(
        select(Invoice.currency, func.sum(Invoice.net))
        .where(
            Invoice.recipient_id == me.company.id,
            Invoice.shipment_id.is_not(None),
            Invoice.status != InvoiceStatus.cancelled,
            Invoice.issued_on >= since,
        )
        .group_by(Invoice.currency)
    )
    hauled = sum((fx.convert(total, cur, currency) for cur, total in carriers), Decimal(0))
    if hauled:
        spent["carrier_payment"] = spent.get("carrier_payment", Decimal(0)) + hauled
    revenue = sum((fx.convert(total, cur, currency) for cur, total in earned), Decimal(0))
    shipper = db.get(Shipper, me.company.id)
    return Overview(
        currency=currency,
        receivable=_ageing([i for i in due if i.issuer_id == me.company.id], fx, currency),
        payable=_ageing([i for i in due if i.recipient_id == me.company.id], fx, currency),
        revenue=revenue,
        expenses=spent,
        expenses_total=sum(spent.values(), Decimal(0)),
        gross_contribution=revenue - sum(spent.values(), Decimal(0)),
        unmatched_payments=db.scalar(
            select(func.count())
            .select_from(Payment)
            .where(Payment.company_id == me.company.id, Payment.status == PaymentStatus.unmatched)
        ),
        credit_limit=shipper and shipper.credit_limit,
        credit_used=credit_exposure(db, shipper) if shipper else None,
        credit_currency=shipper and shipper.credit_currency,
        period_days=days,
    )


class ScheduledPayment(BaseModel):
    due_on: dt.date
    carrier: str
    amount: Num
    currency: str
    reference: str
    # Not yet invoiced: expected from the contract, due date estimated.
    expected: bool


@router.get("/payment-schedule")
def payment_schedule(db: Db, me: Principal = require("finance:read")) -> list[ScheduledPayment]:
    out = [
        ScheduledPayment(
            due_on=i.due_on,
            carrier=i.issuer.legal_name,
            amount=i.gross - i.paid,
            currency=i.currency,
            reference=i.number,
            expected=False,
        )
        for i in db.scalars(select(Invoice).where(Invoice.recipient_id == me.company.id, Invoice.status.in_(OPEN)))
    ]
    invoiced = select(Invoice.shipment_id).where(
        Invoice.recipient_id == me.company.id,
        Invoice.shipment_id.is_not(None),
        Invoice.status != InvoiceStatus.cancelled,
    )
    for s in db.scalars(
        select(Shipment)
        .join(FreightContract, FreightContract.id == Shipment.contract_id)
        .where(
            Shipment.customer_id == me.company.id,
            Shipment.status != ShipmentStatus.cancelled,
            Shipment.id.not_in(invoiced),
        )
    ):
        due = (s.delivered_at or s.scheduled_delivery).date() + dt.timedelta(days=s.contract.payment_terms_days)
        out.append(
            ScheduledPayment(
                due_on=due,
                carrier=s.carrier.legal_name,
                amount=s.contract.price,
                currency=s.contract.currency,
                reference=s.reference,
                expected=True,
            )
        )
    return sorted(out, key=lambda x: x.due_on)


class VatLine(BaseModel):
    tax_code: str
    rate: Num
    direction: Literal["output", "input"]
    currency: str
    net: Num
    vat: Num
    vat_pln: Num
    note_pl: str
    note_en: str


@router.get("/vat")
def vat_report(db: Db, since: dt.date, until: dt.date, me: Principal = require("finance:read")) -> list[VatLine]:
    """Totals per treatment, to support a VAT return. Converted at the latest stored rate, not the statutory day's."""
    fx, rules = Fx(db), {r.code: r for r in db.scalars(select(TaxRule))}
    out = []
    for direction, side in (("output", Invoice.issuer_id), ("input", Invoice.recipient_id)):
        for code, currency, net, vat in db.execute(
            select(Invoice.tax_code, Invoice.currency, func.sum(Invoice.net), func.sum(Invoice.vat))
            .where(
                side == me.company.id,
                Invoice.status != InvoiceStatus.cancelled,
                Invoice.service_date.between(since, until),
            )
            .group_by(Invoice.tax_code, Invoice.currency)
            .order_by(Invoice.tax_code)
        ):
            rule = rules[code]
            out.append(
                VatLine(
                    tax_code=code,
                    rate=rule.rate,
                    direction=direction,
                    currency=currency,
                    net=net,
                    vat=vat,
                    vat_pln=fx.convert(vat, currency, "PLN"),
                    note_pl=rule.note_pl,
                    note_en=rule.note_en,
                )
            )
    return out


# ---------------------------------------------------------------- expenses and profitability


class ExpenseIn(In):
    category: ExpenseCategory
    amount: Decimal = Field(gt=0, le=10_000_000)
    currency: Currency
    incurred_on: dt.date
    shipment_id: uuid.UUID | None = None
    vehicle_id: uuid.UUID | None = None
    litres: Decimal | None = Field(None, gt=0, le=5000)
    description: str | None = Field(None, max_length=300)


class ExpenseOut(Out):
    id: uuid.UUID
    category: str
    amount: Num
    currency: str
    incurred_on: dt.date
    shipment_id: uuid.UUID | None
    vehicle_id: uuid.UUID | None
    litres: Num | None
    description: str | None


@router.post("/expenses", status_code=201)
def add_expense(body: ExpenseIn, db: Db, me: Principal = require("finance:write", "fleet:write")) -> ExpenseOut:
    if body.shipment_id:
        get_visible(db, body.shipment_id, me)
    if body.vehicle_id and getattr(db.get(Vehicle, body.vehicle_id), "company_id", None) != me.company.id:
        raise not_found()
    row = Expense(company_id=me.company.id, **body.model_dump())
    db.add(row)
    db.flush()
    audit(
        db,
        me,
        "expense.recorded",
        "expense",
        row.id,
        category=body.category,
        amount=body.amount,
        currency=body.currency,
    )
    return row


@router.get("/expenses")
def expenses(
    db: Db,
    page: Annotated[Page, Depends()],
    me: Principal = require("finance:read"),
    category: ExpenseCategory | None = None,
) -> list[ExpenseOut]:
    query = select(Expense).where(Expense.company_id == me.company.id)
    if category:
        query = query.where(Expense.category == category)
    return db.scalars(query.order_by(Expense.incurred_on.desc()).limit(page.limit).offset(page.offset))


class Profitability(BaseModel):
    shipment_id: uuid.UUID
    reference: str
    currency: str
    revenue: Num
    # "invoiced", "contracted" (not billed yet) or "none".
    revenue_basis: str
    costs: dict[str, Num]
    costs_total: Num
    gross_contribution: Num
    contribution_margin: float | None
    note: str = "gross_contribution excludes overheads, financing and tax; it is not net profit"


def profitability(db: Session, s: Shipment, company_id: uuid.UUID, fx: Fx, currency: str) -> Profitability:
    """One company's result on one shipment. A forwarder earns what it bills on and pays the carrier."""
    issued = db.scalars(
        select(Invoice).where(
            Invoice.shipment_id == s.id, Invoice.issuer_id == company_id, Invoice.status != InvoiceStatus.cancelled
        )
    ).all()
    contracted = s.contract is not None and s.status != ShipmentStatus.cancelled
    basis = "none"
    revenue = sum((fx.convert(i.net, i.currency, currency) for i in issued), Decimal(0))
    if issued:
        basis = "invoiced"
    elif contracted and s.carrier_id == company_id:
        revenue, basis = fx.convert(s.contract.price, s.contract.currency, currency), "contracted"
    costs: dict[str, Decimal] = {}
    for e in db.scalars(select(Expense).where(Expense.shipment_id == s.id, Expense.company_id == company_id)):
        costs[e.category] = costs.get(e.category, Decimal(0)) + fx.convert(e.amount, e.currency, currency)
    if contracted and s.customer_id == company_id:
        costs.setdefault("carrier_payment", fx.convert(s.contract.price, s.contract.currency, currency))
    fee = (
        db.scalar(
            select(MarketplaceFee).where(
                MarketplaceFee.contract_id == s.contract_id,
                MarketplaceFee.company_id == company_id,
                ~MarketplaceFee.reversed,
            )
        )
        if s.contract_id
        else None
    )
    if fee:
        costs["marketplace_fee"] = fx.convert(fee.amount, fee.currency, currency)
    total = sum(costs.values(), Decimal(0))
    return Profitability(
        shipment_id=s.id,
        reference=s.reference,
        currency=currency,
        revenue=revenue,
        revenue_basis=basis,
        costs=costs,
        costs_total=total,
        gross_contribution=revenue - total,
        contribution_margin=round(float((revenue - total) / revenue), 4) if revenue else None,
    )


@router.get("/profitability")
def profitability_list(
    db: Db, page: Annotated[Page, Depends()], me: Principal = require("finance:read"), currency: Currency | None = None
) -> list[Profitability]:
    fx = Fx(db)
    rows = db.scalars(
        select(Shipment)
        .where(
            or_(Shipment.customer_id == me.company.id, Shipment.carrier_id == me.company.id),
            Shipment.contract_id.is_not(None),
        )
        .order_by(Shipment.created_at.desc())
        .limit(page.limit)
        .offset(page.offset)
    )
    return [profitability(db, s, me.company.id, fx, currency or s.contract.currency) for s in rows]


@router.get("/profitability/{shipment_id}")
def shipment_profitability(
    shipment_id: uuid.UUID, db: Db, me: Principal = require("finance:read"), currency: Currency | None = None
) -> Profitability:
    s = get_visible(db, shipment_id, me)
    return profitability(
        db, s, me.company.id, Fx(db), currency or (s.contract.currency if s.contract else me.company.currency)
    )

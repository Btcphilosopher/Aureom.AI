from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.calendar import adjust
from ...shared.errors import DomainError
from ...shared.validators import normalise_iban, validate_nip
from ...shared.web import Where, page
from . import service

router = APIRouter(prefix="/payments", tags=["Payments"])
Amount = Field(gt=0, max_digits=18, decimal_places=2)
RAILS = "^(INTERNAL|ELIXIR|EXPRESS_ELIXIR|SEPA|SWIFT|TARGET|SORBNET)$"


class Transfer(BaseModel):
    debtor_account_id: int
    creditor_name: str = Field(min_length=2, max_length=140)
    creditor_iban: str = Field(min_length=4, max_length=42)
    creditor_bic: str | None = None
    creditor_country: str | None = Field(default=None, pattern="^[A-Z]{2}$")
    amount: Decimal = Amount
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    title: str = Field(min_length=1, max_length=140)
    execute_on: date | None = None
    instant: bool = False
    rail: str | None = Field(default=None, pattern=RAILS)
    charge_bearer: str = Field(default="SHA", pattern="^(SHA|OUR|BEN)$")


class TaxPayment(BaseModel):
    debtor_account_id: int
    identifier: str = Field(pattern=r"^\d{10,11}$")
    form: str = Field(pattern=r"^[A-Z0-9-]{2,10}$")
    period: str = Field(pattern=r"^\d{2}[MKRPJ]?\d{0,4}$")
    amount: Decimal = Amount
    execute_on: date | None = None


class StandingOrder(BaseModel):
    account_id: int
    creditor_name: str = Field(min_length=2, max_length=140)
    creditor_iban: str
    amount: Decimal = Amount
    title: str = Field(min_length=1, max_length=140)
    frequency: str = Field(pattern="^(WEEKLY|MONTHLY|QUARTERLY|YEARLY)$")
    start_on: date
    end_on: date | None = None


class Mandate(BaseModel):
    account_id: int
    reference: str = Field(pattern=r"^[A-Z0-9/-]{3,35}$")
    creditor_name: str = Field(min_length=2, max_length=140)
    creditor_nip: str
    creditor_iban: str
    max_amount: Decimal | None = Field(default=None, gt=0)


class Collection(BaseModel):
    reference: str
    amount: Decimal = Amount
    title: str = Field(min_length=1, max_length=140)


class Batch(BaseModel):
    account_id: int
    kind: str = Field(pattern="^(BULK|SALARY)$")
    content: str = Field(min_length=10, max_length=3_000_000)


class Incoming(BaseModel):
    creditor_iban: str
    debtor_name: str = Field(min_length=2, max_length=140)
    debtor_iban: str | None = None
    amount: Decimal = Amount
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    title: str = Field(min_length=1, max_length=140)
    rail: str = Field(default="ELIXIR", pattern="^(ELIXIR|EXPRESS_ELIXIR|SEPA|SWIFT|TARGET|BLIK|SORBNET)$")


class BlikRedeem(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")
    merchant: str = Field(min_length=2, max_length=80)
    merchant_iban: str
    amount: Decimal = Amount


class ReturnCode(BaseModel):
    code: str = Field(default="AC04", pattern="^[A-Z0-9]{4}$")


@router.get("/monitor")
def monitor(days: int = 30, ctx: Ctx = Depends(permit("payments.view"))):
    with ctx.tx(readonly=True) as db:
        return service.monitor(db, max(1, min(days, 366)))


@router.get("")
def search(q: str = "", status: str = "", rail: str = "", kind: str = "", direction: str = "", date_from: date | None = None, date_to: date | None = None,
           account_id: int | None = None, batch_id: int | None = None, limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("payments.view"))):
    w = (Where().add("status=%s", status).add("rail=%s", rail).add("kind=%s", kind).add("direction=%s", direction).add("COALESCE(booked_on, execute_on) >= %s", date_from)
         .add("COALESCE(booked_on, execute_on) <= %s", date_to).add("(debtor_account_id=%s OR creditor_account_id=%s)", account_id).add("batch_id=%s", batch_id)
         .add("(reference ILIKE %s OR creditor_name ILIKE %s OR debtor_name ILIKE %s OR title ILIKE %s OR creditor_iban LIKE %s)", f"%{q}%" if q else ""))
    with ctx.tx() as db:
        return page(db, """id, reference, direction, kind, rail, status, debtor_name, debtor_iban, creditor_name, creditor_iban, creditor_country, amount, currency, debit_amount, debit_currency,
            fee, title, execute_on, booked_on, failure_code, created_at, completed_at""", "payments.payments", w, "id DESC", limit, offset)


@router.get("/rails")
def rail_list(ctx: Ctx = Depends(permit("payments.view"))):
    from ...shared.config import settings
    with ctx.tx() as db:
        waiting = {r["rail"]: r for r in db.all("""SELECT rail, count(*) AS n, sum(amount * fx.mid(currency, core.business_date())) AS value_pln FROM payments.payments
            WHERE status IN ('ACCEPTED','SENT') AND direction='OUT' GROUP BY 1""")}
    out = []
    for code in ("ELIXIR", "EXPRESS_ELIXIR", "BLIK", "SEPA", "SWIFT", "TARGET", "SORBNET"):
        r = service.rails.get(code)
        out.append({"code": code, "mode": settings().payment_rails, "instant": r.instant, "currencies": sorted(getattr(r, "currencies", None) or []), "maximum": getattr(r, "maximum", None),
                    "waiting": waiting.get(code, {}).get("n", 0), "waiting_pln": waiting.get(code, {}).get("value_pln", 0)})
    return out


@router.post("", status_code=201)
def create(body: Transfer, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        return service.create(db, **body.model_dump(), key=ctx.idem())


@router.post("/tax", status_code=201)
def tax(body: TaxPayment, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        return service.create(db, debtor_account_id=body.debtor_account_id, creditor_name="Urząd Skarbowy", creditor_iban=service.tax_account(body.identifier), amount=body.amount,
                              title=f"/TI/{body.identifier}/OKR/{body.period}/SFP/{body.form}", execute_on=body.execute_on, kind="TAX", rail="ELIXIR",
                              extra={"form": body.form, "period": body.period}, key=ctx.idem())


@router.post("/incoming", status_code=201)
def incoming(body: Incoming, ctx: Ctx = Depends(permit("payments.operate"))):
    """Sandbox entry point for payments arriving from a rail."""
    with ctx.tx() as db:
        p = service.receive(db, **body.model_dump(), key=ctx.idem())
        db.audit("payment.received", "payment", p["id"], reference=p["reference"], amount=p["amount"], currency=p["currency"])
        return p


@router.post("/sessions/{rail}")
def session(rail: str, ctx: Ctx = Depends(permit("payments.operate"))):
    if rail not in ("ELIXIR", "SEPA", "SWIFT"):
        raise DomainError("VALIDATION", field="rail")
    with ctx.tx() as db:
        return service.run_session(db, rail)


@router.get("/standing-orders")
def standing_orders(status: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("payments.view"))):
    w = Where().add("s.status=%s", status)
    with ctx.tx() as db:
        return page(db, "s.*, a.number AS account, c.display_name AS customer", "payments.standing_orders s JOIN core.accounts a ON a.id=s.account_id JOIN crm.customers c ON c.id=a.customer_id", w, "s.next_run, s.id", limit, offset)


def add_standing_order(db, d: dict) -> dict:
    if d["start_on"] < db.today:
        raise DomainError("VALIDATION", field="start_on")
    a = db.need("SELECT currency FROM core.accounts WHERE id=%s AND kind='CUSTOMER' AND status='ACTIVE' AND matures_on IS NULL", (d["account_id"],))
    if a["currency"] != "PLN":
        raise DomainError("CURRENCY_MISMATCH")
    o = db.insert("payments.standing_orders", **{**d, "creditor_iban": normalise_iban(d["creditor_iban"])}, next_run=d["start_on"], created_by=db.user_id)
    db.audit("standing_order.created", "standing_order", o["id"], amount=d["amount"], frequency=d["frequency"])
    return o


@router.post("/standing-orders", status_code=201)
def create_standing_order(body: StandingOrder, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        return add_standing_order(db, body.model_dump())


@router.post("/standing-orders/{order_id}/{status}")
def standing_order_status(order_id: int, status: str, ctx: Ctx = Depends(permit("payments.create"))):
    if status not in ("ACTIVE", "PAUSED", "ENDED"):
        raise DomainError("VALIDATION", field="status")
    with ctx.tx() as db:
        o = db.need("UPDATE payments.standing_orders SET status=%s WHERE id=%s AND status<>'ENDED' RETURNING *", (status, order_id))
        db.audit("standing_order." + status.lower(), "standing_order", order_id)
        return o


@router.get("/mandates")
def mandates(limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("payments.view"))):
    with ctx.tx() as db:
        return page(db, "m.*, a.number AS account, c.display_name AS customer", "payments.mandates m JOIN core.accounts a ON a.id=m.account_id JOIN crm.customers c ON c.id=a.customer_id", Where(), "m.id DESC", limit, offset)


@router.post("/mandates", status_code=201)
def create_mandate(body: Mandate, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        m = db.insert("payments.mandates", **{**body.model_dump(), "creditor_iban": normalise_iban(body.creditor_iban), "creditor_nip": validate_nip(body.creditor_nip)}, signed_on=db.today)
        db.audit("mandate.created", "mandate", m["id"], reference=body.reference)
        return m


@router.post("/mandates/{mandate_id}/revoke")
def revoke_mandate(mandate_id: int, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        m = db.need("UPDATE payments.mandates SET status='REVOKED' WHERE id=%s AND status='ACTIVE' RETURNING *", (mandate_id,))
        db.audit("mandate.revoked", "mandate", mandate_id)
        return m


@router.post("/direct-debits/collect", status_code=201)
def collect(body: Collection, ctx: Ctx = Depends(permit("payments.operate"))):
    with ctx.tx() as db:
        return service.collect_direct_debit(db, body.reference, body.amount, body.title, ctx.idem())


@router.get("/batches")
def batches(limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("payments.view"))):
    with ctx.tx() as db:
        return page(db, "b.*, a.number AS account, c.display_name AS customer", "payments.batches b JOIN core.accounts a ON a.id=b.account_id JOIN crm.customers c ON c.id=a.customer_id", Where(), "b.id DESC", limit, offset)


@router.post("/batches", status_code=202)
def submit_batch(body: Batch, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        return service.submit_batch(db, body.account_id, body.kind, body.content)


@router.post("/blik/redeem", status_code=201)
def redeem_blik(body: BlikRedeem, ctx: Ctx = Depends(permit("payments.operate"))):
    """Sandbox entry point: a merchant's acquirer presents a customer's BLIK code."""
    with ctx.tx() as db:
        return service.redeem_blik_code(db, body.code, body.merchant, body.merchant_iban, body.amount, ctx.idem())


@router.get("/calendar/next")
def next_day(day: date, ctx: Ctx = Depends(permit())):
    return {"date": adjust(day)}


@router.get("/{payment_id}")
def detail(payment_id: int, ctx: Ctx = Depends(permit("payments.view"))):
    with ctx.tx() as db:
        p = db.need("SELECT p.*, u.display_name AS created_by_name FROM payments.payments p LEFT JOIN iam.users u ON u.id=p.created_by WHERE p.id=%s", (payment_id,))
        p["events"] = db.all("SELECT e.*, u.display_name AS user_name FROM payments.events e LEFT JOIN iam.users u ON u.id=e.user_id WHERE payment_id=%s ORDER BY e.id", (payment_id,))
        p["messages"] = db.all("SELECT id, rail, format, direction, body, at FROM payments.messages WHERE payment_id=%s ORDER BY id", (payment_id,))
        p["alerts"] = db.all("SELECT id, rule_code, severity, status FROM compliance.alerts WHERE payment_id=%s", (payment_id,)) if ctx.user.can("compliance.view") else []
        p["entries"] = db.all("""SELECT j.txn_id, j.kind, e.side, e.amount, e.currency, a.number AS account, g.name_en AS gl_en, g.name_pl AS gl_pl, a.gl_code FROM core.journals j
            JOIN core.entries e ON e.journal_id=j.id JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code
            WHERE j.id IN (%s,%s) OR j.reversal_of=%s ORDER BY j.id, e.line_no""", (p["journal_id"], p["settlement_journal_id"], p["journal_id"]))
        return p


@router.post("/{payment_id}/cancel")
def cancel(payment_id: int, ctx: Ctx = Depends(permit("payments.create"))):
    with ctx.tx() as db:
        return service.cancel(db, payment_id)


@router.post("/{payment_id}/return")
def return_payment(payment_id: int, body: ReturnCode, ctx: Ctx = Depends(permit("payments.operate"))):
    with ctx.tx() as db:
        return service.return_payment(db, payment_id, body.code)

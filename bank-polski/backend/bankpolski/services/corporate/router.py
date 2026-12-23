from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.web import Where, page
from . import service

router = APIRouter(prefix="/corporate", tags=["Corporate Banking"])


class Trade(BaseModel):
    kind: str = Field(pattern="^(LETTER_OF_CREDIT|GUARANTEE|INVOICE_FINANCING)$")
    customer_id: int
    account_id: int
    counterparty: str = Field(min_length=2, max_length=140)
    counterparty_country: str = Field(default="PL", pattern="^[A-Z]{2}$")
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    advance_pct: Decimal | None = Field(default=None, gt=0, le=1)
    fee_rate: Decimal = Field(default=Decimal("0.015"), ge=0, le=Decimal("0.1"))
    expires_on: date
    terms: str | None = Field(default=None, max_length=2000)


class Mandate(BaseModel):
    customer_id: int
    kind: str = Field(pattern="^(M_AND_A_ADVISORY|EQUITY_PARTICIPATION|MEZZANINE|CAPITAL_RAISING)$")
    title: str = Field(min_length=5, max_length=200)
    value_pln: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    fee_pct: Decimal = Field(default=Decimal("0.01"), gt=0, le=Decimal("0.1"))
    target_close: date | None = None


class Policy(BaseModel):
    from_amount_pln: Decimal = Field(ge=0)
    approvals: int = Field(ge=0, le=5)


class Note(BaseModel):
    note: str = Field(min_length=3, max_length=500)


@router.get("/clients")
def clients(q: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("corporate.view"))):
    w = Where("c.kind='COMPANY'").add("(c.display_name ILIKE %s OR co.nip LIKE %s)", f"%{q}%" if q else "")
    with ctx.tx() as db:
        return page(db, """c.id, c.number, c.display_name, co.nip, co.industry, co.annual_revenue, c.kyc_status, c.risk_class,
            COALESCE((SELECT sum(b.balance*fx.mid(a.currency,core.business_date())) FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id WHERE a.customer_id=c.id AND a.kind='CUSTOMER'),0) AS deposits_pln,
            COALESCE((SELECT sum(b.balance*fx.mid(l.currency,core.business_date())) FROM lending.loans l JOIN core.account_balances b ON b.account_id=l.account_id WHERE l.customer_id=c.id AND l.status='ACTIVE'),0) AS loans_pln,
            COALESCE((SELECT sum(t.amount*fx.mid(t.currency,core.business_date())) FROM corporate.trade_instruments t WHERE t.customer_id=c.id AND t.status IN ('ISSUED','DOCUMENTS_PRESENTED')),0) AS trade_pln""",
                    "crm.customers c JOIN crm.companies co ON co.customer_id=c.id", w, "loans_pln DESC, c.id", limit, offset)


@router.get("/clients/{customer_id}")
def client(customer_id: int, ctx: Ctx = Depends(permit("corporate.view"))):
    with ctx.tx(readonly=True) as db:
        return service.dashboard(db, customer_id)


@router.put("/clients/{customer_id}/policies")
def set_policy(customer_id: int, body: Policy, ctx: Ctx = Depends(permit("corporate.approve", step_up=True))):
    """The company's own signing rule: how many signatories a payment needs from a given amount."""
    with ctx.tx() as db:
        db.need("SELECT 1 FROM crm.companies WHERE customer_id=%s", (customer_id,))
        db.exec("INSERT INTO payments.approval_policies(customer_id, from_amount_pln, approvals) VALUES (%s,%s,%s) ON CONFLICT (customer_id, from_amount_pln) DO UPDATE SET approvals=EXCLUDED.approvals", (customer_id, body.from_amount_pln, body.approvals))
        db.audit("company.signing_rule", "customer", customer_id, **body.model_dump())
        return body


@router.get("/trade")
def trade(kind: str = "", status: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("corporate.view"))):
    with ctx.tx() as db:
        return page(db, "t.*, c.display_name AS customer", "corporate.trade_instruments t JOIN crm.customers c ON c.id=t.customer_id", Where().add("t.kind=%s", kind).add("t.status=%s", status), "t.id DESC", limit, offset)


@router.post("/trade", status_code=202)
def propose(body: Trade, ctx: Ctx = Depends(permit("corporate.operate"))):
    with ctx.tx() as db:
        return service.propose(db, body.model_dump())


@router.post("/trade/{instrument_id}/documents")
def documents(instrument_id: int, body: Note, ctx: Ctx = Depends(permit("corporate.operate"))):
    with ctx.tx() as db:
        return service.present_documents(db, instrument_id, body.note)


@router.post("/trade/{instrument_id}/pay")
def pay(instrument_id: int, ctx: Ctx = Depends(permit("corporate.approve", step_up=True))):
    with ctx.tx() as db:
        return service.pay(db, instrument_id)


@router.get("/mandates")
def mandates(ctx: Ctx = Depends(permit("corporate.view"))):
    with ctx.tx() as db:
        return db.all("SELECT m.*, c.display_name AS customer, round(m.value_pln*m.fee_pct*m.probability,2) AS expected_fee FROM corporate.merchant_mandates m JOIN crm.customers c ON c.id=m.customer_id ORDER BY m.stage IN ('CLOSED','ABANDONED'), m.target_close")


@router.post("/mandates", status_code=201)
def create_mandate(body: Mandate, ctx: Ctx = Depends(permit("corporate.operate"))):
    with ctx.tx() as db:
        db.need("SELECT 1 FROM crm.companies WHERE customer_id=%s", (body.customer_id,))
        m = db.insert("corporate.merchant_mandates", **body.model_dump())
        db.audit("mandate.created", "merchant_mandate", m["id"], kind=body.kind, value_pln=body.value_pln)
        return m


@router.post("/mandates/{mandate_id}/{stage}")
def move_mandate(mandate_id: int, stage: str, ctx: Ctx = Depends(permit("corporate.operate"))):
    from ...shared.errors import DomainError
    if stage not in ("DUE_DILIGENCE", "DEAL_STRUCTURING", "EXECUTION", "CLOSED", "ABANDONED"):
        raise DomainError("VALIDATION", field="stage")
    with ctx.tx() as db:
        return service.move_mandate(db, mandate_id, stage, ctx.user.can("corporate.approve"))

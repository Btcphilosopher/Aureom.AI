"""Customer-facing banking. Every query is limited to the signed-in customer; staff functions are never reused without that limit."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from ...shared.web import Where, page
from ..accounts import service as accounts
from ..accounts.router import statement_response
from ..corporate import service as corporate
from ..customers import service as customers
from ..lending import service as lending
from ..payments import service as payments
from ..payments.router import Batch, StandingOrder, TaxPayment, Transfer, add_standing_order

router = APIRouter(prefix="/portal", tags=["Customer Banking"])
view, pay = permit("portal.view"), permit("portal.pay")
pay_confirmed = permit("portal.pay", step_up=True)
Amount = Field(gt=0, max_digits=18, decimal_places=2)


class OpenAccount(BaseModel):
    product_code: str
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    funding_account_id: int | None = None
    amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    maturity_action: str = Field(default="PAY_OUT", pattern="^(PAY_OUT|ROLL_OVER)$")
    name: str | None = Field(default=None, max_length=60)


class LoanApplication(BaseModel):
    product_code: str
    amount: Decimal = Amount
    term_months: int = Field(ge=1, le=420)
    repayment_type: str = Field(default="ANNUITY", pattern="^(ANNUITY|DECREASING|BULLET)$")
    settlement_account_id: int
    purpose: str = Field(min_length=3, max_length=300)
    monthly_income: Decimal = Field(default=Decimal(0), ge=0)
    monthly_obligations: Decimal = Field(default=Decimal(0), ge=0)
    annual_cash_flow: Decimal = Decimal(0)
    annual_debt_service: Decimal = Field(default=Decimal(0), ge=0)
    collateral_type: str | None = None
    collateral_value: Decimal = Field(default=Decimal(0), ge=0)
    collateral_ref: str | None = None


class CardSettings(BaseModel):
    daily_limit: Decimal = Field(ge=0, le=50000)
    online_enabled: bool
    contactless_enabled: bool


class Message(BaseModel):
    subject: str = Field(min_length=2, max_length=140)
    body: str = Field(min_length=2, max_length=4000)


class BlikPhone(BaseModel):
    account_id: int
    phone: str = Field(pattern=r"^\+48\d{9}$")
    name: str = Field(min_length=2, max_length=80)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    title: str = Field(default="Przelew na telefon", max_length=140)


class CreditCard(BaseModel):
    limit: Decimal = Field(gt=0, max_digits=18, decimal_places=2)


@router.get("/overview")
def overview(ctx: Ctx = Depends(view)):
    c = ctx.user.customer_id
    with ctx.tx() as db:
        me = db.need("SELECT number, kind, display_name, kyc_status FROM crm.customers WHERE id=%s", (c,))
        h = customers.holdings(db, c)
        return {"customer": me, **h, "unread_messages": db.val("SELECT count(*) FROM crm.messages WHERE customer_id=%s AND from_bank AND read_at IS NULL", (c,)),
                "pending_approvals": db.val("SELECT count(*) FROM iam.approval_requests WHERE scope='CUSTOMER' AND customer_id=%s AND status='PENDING'", (c,)),
                "upcoming": db.all("""SELECT p.id, p.creditor_name, p.amount, p.currency, p.execute_on, p.status, p.title FROM payments.payments p JOIN core.accounts a ON a.id=p.debtor_account_id
                    WHERE a.customer_id=%s AND p.status IN ('SCHEDULED','PENDING_APPROVAL','HELD') ORDER BY p.execute_on LIMIT 10""", (c,)),
                "recent": db.all("""SELECT e.id, j.txn_id, j.description, j.kind, e.booking_date, e.side, e.amount, e.currency, a.number AS account, a.id AS account_id FROM core.entries e JOIN core.journals j ON j.id=e.journal_id JOIN core.accounts a ON a.id=e.account_id
                    WHERE a.customer_id=%s AND a.kind='CUSTOMER' ORDER BY e.id DESC LIMIT 12""", (c,)),
                "balance_history": _balance_history(db, c)}


def _balance_history(db, customer_id: int, days: int = 90) -> list[dict]:
    """End-of-day PLN total, rebuilt backwards from today's balances."""
    now = db.val("SELECT COALESCE(sum(b.balance*fx.mid(a.currency,core.business_date())),0) FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id WHERE a.customer_id=%s AND a.kind='CUSTOMER'", (customer_id,))
    moves = {r["d"]: r["v"] for r in db.all("""SELECT e.booking_date AS d, sum(CASE e.side WHEN 'C' THEN e.amount_pln ELSE -e.amount_pln END) AS v FROM core.entries e JOIN core.accounts a ON a.id=e.account_id
        WHERE a.customer_id=%s AND a.kind='CUSTOMER' AND e.booking_date > %s GROUP BY 1""", (customer_id, db.today - timedelta(days)))}
    out, d = [], db.today
    for _ in range(days):
        out.append({"date": d, "balance": round(now, 2)})
        now -= moves.get(d, 0)
        d -= timedelta(1)
    return out[::-1]


@router.get("/profile")
def profile(ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        p = customers.full_profile(db, ctx.user.customer_id, sensitive=False)
        for k in ("risk_class", "kyc_verified_by", "manager_id", "created_by", "pep"):  # internal assessments are not shown here
            p.pop(k, None)
        return p


@router.get("/accounts/{account_id}/transactions")
def transactions(account_id: int, q: str = "", date_from: date | None = None, date_to: date | None = None, limit: int = 50, offset: int = 0, ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        accounts.own_account(db, account_id, ctx.user.customer_id)
        return accounts.transactions(db, account_id, date_from=date_from, date_to=date_to, q=q, limit=limit, offset=offset)


@router.get("/accounts/{account_id}/statement")
def statement(account_id: int, period_from: date, period_to: date, format: str = "json", ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        accounts.own_account(db, account_id, ctx.user.customer_id)
        return statement_response(accounts.make_statement(db, account_id, period_from, period_to), format, ctx.user.locale)


@router.post("/accounts", status_code=201)
def open_account(body: OpenAccount, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        return accounts.open_account(db, ctx.user.customer_id, body.product_code, body.currency, name=body.name, funding_account_id=body.funding_account_id, amount=body.amount, maturity_action=body.maturity_action, key=ctx.idem())


@router.post("/accounts/{account_id}/break")
def break_deposit(account_id: int, ctx: Ctx = Depends(pay_confirmed)):
    """Close a term deposit early. Accrued interest is lost and the capital returns to the funding account."""
    with ctx.tx() as db:
        a = accounts.own_account(db, account_id, ctx.user.customer_id)
        if not a["matures_on"]:
            raise DomainError("INVALID_STATE")
        return accounts.close_account(db, account_id, a["payout_account_id"])


@router.post("/transfers", status_code=201)
def transfer(body: Transfer, ctx: Ctx = Depends(pay_confirmed)):
    with ctx.tx() as db:
        return _public(payments.create(db, **body.model_dump(), key=ctx.idem(), customer_id=ctx.user.customer_id))


def _public(p: dict) -> dict:
    """What a customer may see. A sanctions hold is shown as 'in verification' without naming the reason."""
    return {k: p[k] for k in ("id", "reference", "status", "rail", "amount", "currency", "debit_amount", "debit_currency", "fx_rate", "fee", "creditor_name", "creditor_iban", "title", "execute_on", "booked_on", "kind", "direction") if k in p} | {
        "failure_code": None if p.get("failure_code") == "SANCTIONS" else p.get("failure_code")}


@router.get("/payments")
def my_payments(status: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(view)):
    w = Where("(a.customer_id=%s)")
    w.params.append(ctx.user.customer_id)
    w.add("p.status=%s", status)
    with ctx.tx() as db:
        r = page(db, "p.*", "payments.payments p JOIN core.accounts a ON a.id=p.debtor_account_id", w, "p.id DESC", limit, offset)
        return {"items": [_public(p) for p in r["items"]], "total": r["total"]}


@router.post("/payments/{payment_id}/cancel")
def cancel(payment_id: int, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        return _public(payments.cancel(db, payment_id, ctx.user.customer_id))


@router.post("/tax", status_code=201)
def tax(body: TaxPayment, ctx: Ctx = Depends(pay_confirmed)):
    with ctx.tx() as db:
        return _public(payments.create(db, debtor_account_id=body.debtor_account_id, creditor_name="Urząd Skarbowy", creditor_iban=payments.tax_account(body.identifier), amount=body.amount, title=f"/TI/{body.identifier}/OKR/{body.period}/SFP/{body.form}",
                                       execute_on=body.execute_on, kind="TAX", rail="ELIXIR", extra={"form": body.form, "period": body.period}, key=ctx.idem(), customer_id=ctx.user.customer_id))


@router.post("/batches", status_code=202)
def batch(body: Batch, ctx: Ctx = Depends(pay_confirmed)):
    with ctx.tx() as db:
        return payments.submit_batch(db, body.account_id, body.kind, body.content, ctx.user.customer_id)


@router.get("/standing-orders")
def standing_orders(ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        return db.all("SELECT s.*, a.number AS account FROM payments.standing_orders s JOIN core.accounts a ON a.id=s.account_id WHERE a.customer_id=%s ORDER BY s.status, s.next_run", (ctx.user.customer_id,))


@router.post("/standing-orders", status_code=201)
def create_standing_order(body: StandingOrder, ctx: Ctx = Depends(pay_confirmed)):
    with ctx.tx() as db:
        accounts.own_account(db, body.account_id, ctx.user.customer_id)
        return add_standing_order(db, body.model_dump())


@router.post("/standing-orders/{order_id}/cancel")
def cancel_standing_order(order_id: int, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        o = db.need("UPDATE payments.standing_orders s SET status='ENDED' FROM core.accounts a WHERE a.id=s.account_id AND a.customer_id=%s AND s.id=%s AND s.status<>'ENDED' RETURNING s.id, s.status", (ctx.user.customer_id, order_id))
        db.audit("standing_order.ended", "standing_order", order_id)
        return o


@router.get("/mandates")
def mandates(ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        return db.all("SELECT m.*, a.number AS account FROM payments.mandates m JOIN core.accounts a ON a.id=m.account_id WHERE a.customer_id=%s ORDER BY m.id", (ctx.user.customer_id,))


@router.post("/mandates/{mandate_id}/revoke")
def revoke_mandate(mandate_id: int, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        m = db.need("UPDATE payments.mandates m SET status='REVOKED' FROM core.accounts a WHERE a.id=m.account_id AND a.customer_id=%s AND m.id=%s AND m.status='ACTIVE' RETURNING m.id, m.status", (ctx.user.customer_id, mandate_id))
        db.audit("mandate.revoked", "mandate", mandate_id)
        return m


@router.post("/blik/code", status_code=201)
def blik_code(account_id: int, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        r = payments.issue_blik_code(db, account_id, ctx.user.customer_id)
        db.audit("blik.code_issued", "account", account_id)
        return r


@router.post("/blik/phone", status_code=201)
def blik_phone(body: BlikPhone, ctx: Ctx = Depends(pay_confirmed)):
    with ctx.tx() as db:
        return _public(payments.blik_to_phone(db, body.account_id, body.phone, body.name, body.amount, body.title, ctx.idem(), ctx.user.customer_id))


@router.get("/loan-applications")
def loan_applications(ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        return db.all("""SELECT a.id, a.reference, a.product_code, p.name_en, p.name_pl, a.amount, a.currency, a.term_months, a.status, a.created_at, CASE WHEN a.status='DECLINED' THEN a.decision_reason END AS decision_reason
            FROM lending.applications a JOIN lending.products p ON p.code=a.product_code WHERE a.customer_id=%s ORDER BY a.id DESC""", (ctx.user.customer_id,))


@router.post("/loan-applications", status_code=201)
def apply(body: LoanApplication, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        r = lending.apply(db, {**body.model_dump(), "customer_id": ctx.user.customer_id})
        return {k: r[k] for k in ("id", "reference", "status", "amount", "term_months")}


@router.get("/loans/{loan_id}/schedule")
def loan_schedule(loan_id: int, ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        db.need("SELECT 1 FROM lending.loans WHERE id=%s AND customer_id=%s", (loan_id, ctx.user.customer_id))
        return db.all("SELECT no, due_date, principal, interest, closing, status, paid_on FROM lending.schedule WHERE loan_id=%s ORDER BY no", (loan_id,))


def _own_card(db, card_id: int, customer_id: int) -> dict:
    return db.need("SELECT * FROM core.cards WHERE id=%s AND customer_id=%s", (card_id, customer_id))


@router.get("/cards/{card_id}/transactions")
def card_transactions(card_id: int, ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        _own_card(db, card_id, ctx.user.customer_id)
        return db.all("SELECT id, merchant, mcc, amount, currency, channel, status, decline_code, booked_on FROM core.card_transactions WHERE card_id=%s ORDER BY id DESC LIMIT 100", (card_id,))


@router.post("/cards", status_code=202)
def request_credit_card(body: CreditCard, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        r = accounts.request_credit_card(db, ctx.user.customer_id, body.limit)
        return {"id": r["id"], "status": r["status"]}


@router.put("/cards/{card_id}/settings")
def card_settings(card_id: int, body: CardSettings, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        card = _own_card(db, card_id, ctx.user.customer_id)
        if body.daily_limit > card["daily_limit"] and not ctx.user.stepped_up:  # raising a limit needs a fresh code, lowering it does not
            raise DomainError("STEP_UP_REQUIRED")
        db.exec("UPDATE core.cards SET daily_limit=%s, online_enabled=%s, contactless_enabled=%s WHERE id=%s", (body.daily_limit, body.online_enabled, body.contactless_enabled, card_id))
        db.audit("card.settings", "card", card_id, **body.model_dump())
        return body


@router.post("/cards/{card_id}/{action}")
def card_action(card_id: int, action: str, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        _own_card(db, card_id, ctx.user.customer_id)
        c = accounts.move_card(db, card_id, action)
        return {"id": c["id"], "status": c["status"]}


@router.get("/messages")
def messages(ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        rows = db.all("SELECT id, from_bank, subject, body, sent_at, read_at FROM crm.messages WHERE customer_id=%s ORDER BY id DESC LIMIT 200", (ctx.user.customer_id,))
        db.exec("UPDATE crm.messages SET read_at=now() WHERE customer_id=%s AND from_bank AND read_at IS NULL", (ctx.user.customer_id,))
        return rows


@router.post("/messages", status_code=201)
def send_message(body: Message, ctx: Ctx = Depends(view)):
    with ctx.tx() as db:
        m = db.insert("crm.messages", customer_id=ctx.user.customer_id, from_bank=False, author_id=ctx.user.user_id, subject=body.subject, body=body.body)
        db.audit("message.received", "customer", ctx.user.customer_id, message=m["id"])
        return {"id": m["id"], "sent_at": m["sent_at"]}


@router.get("/consents")
def consents(ctx: Ctx = Depends(view)):
    """Permission dashboard for third-party access (PSD2, and required explicitly by the PSR proposal)."""
    with ctx.tx() as db:
        return db.all("SELECT * FROM compliance.psd2_consents WHERE customer_id=%s ORDER BY granted_at DESC", (ctx.user.customer_id,))


@router.post("/consents/{consent_id}/revoke")
def revoke_consent(consent_id: uuid.UUID, ctx: Ctx = Depends(pay)):
    with ctx.tx() as db:
        c = db.need("UPDATE compliance.psd2_consents SET revoked_at=now() WHERE id=%s AND customer_id=%s AND revoked_at IS NULL RETURNING id, revoked_at", (consent_id, ctx.user.customer_id))
        db.audit("consent.revoked", "consent", consent_id)
        return c


@router.get("/company")
def company(ctx: Ctx = Depends(view)):
    """Cash position, cash flow, facilities and signing rules of a corporate customer."""
    with ctx.tx(readonly=True) as db:
        d = corporate.dashboard(db, ctx.user.customer_id)
        d["company"].pop("risk_class")
        for f in d["facilities"]:
            f.pop("stage")
        return d

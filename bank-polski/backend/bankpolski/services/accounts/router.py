from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.web import Where, page
from . import service

router = APIRouter(prefix="/accounts", tags=["Accounts"])
Amount = Field(gt=0, max_digits=18, decimal_places=2)


class Open(BaseModel):
    customer_id: int
    product_code: str
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    name: str | None = Field(default=None, max_length=80)
    co_holders: list[int] = []
    funding_account_id: int | None = None
    amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    maturity_action: str = Field(default="PAY_OUT", pattern="^(PAY_OUT|ROLL_OVER)$")


class Cash(BaseModel):
    direction: str = Field(pattern="^(DEPOSIT|WITHDRAWAL)$")
    amount: Decimal = Amount
    description: str = Field(default="", max_length=140)


class Restriction(BaseModel):
    block_debit: bool
    block_credit: bool
    reason: str = Field(min_length=5, max_length=500)


class Hold(BaseModel):
    amount: Decimal = Amount
    reason: str = Field(min_length=3, max_length=200)
    reference: str | None = None


class Close(BaseModel):
    payout_account_id: int | None = None


class CardOrder(BaseModel):
    customer_id: int


class CreditCard(BaseModel):
    customer_id: int
    limit: Decimal = Amount


class Authorisation(BaseModel):
    merchant: str = Field(min_length=2, max_length=80)
    mcc: str = Field(default="5411", pattern=r"^\d{4}$")
    amount: Decimal = Amount
    channel: str = Field(default="POS", pattern="^(POS|CONTACTLESS|ONLINE|ATM)$")


@router.get("/products")
def products(ctx: Ctx = Depends(permit("customers.view", "accounts.view", "portal.view"))):
    with ctx.tx() as db:
        return db.all("SELECT * FROM core.products WHERE active ORDER BY family, code")


@router.get("")
def search(q: str = "", family: str = "", currency: str = "", status: str = "", customer_id: int | None = None, limit: int = 50, offset: int = 0,
           ctx: Ctx = Depends(permit("accounts.view"))):
    w = (Where("a.kind<>'INTERNAL'", "a.product_code IS NOT NULL").add("p.family=%s", family).add("a.currency=%s", currency).add("a.status=%s", status).add("a.customer_id=%s", customer_id)
         .add("(a.number ILIKE %s OR c.display_name ILIKE %s OR c.number ILIKE %s)", f"%{q.replace(' ', '') if any(ch.isdigit() for ch in q) else q}%" if q else ""))
    with ctx.tx() as db:
        return page(db, """a.id, a.number, a.name, a.currency, a.status, a.block_debit, a.block_credit, a.opened_on, a.matures_on, a.product_code, p.name_en AS product_en, p.name_pl AS product_pl,
              p.family, COALESCE(a.interest_rate, p.interest_rate) AS interest_rate, c.id AS customer_id, c.display_name AS customer, b.balance, b.available, b.held""",
                    "core.accounts a JOIN crm.customers c ON c.id=a.customer_id JOIN core.products p ON p.code=a.product_code JOIN core.account_balances b ON b.account_id=a.id",
                    w, "a.id DESC", limit, offset)


@router.get("/deposits/summary")
def deposit_summary(ctx: Ctx = Depends(permit("accounts.view"))):
    with ctx.tx(readonly=True) as db:
        return {"by_product": db.all("""SELECT p.code, p.name_en, p.name_pl, p.family, a.currency, count(*) AS accounts, sum(b.balance) AS balance,
                    sum(b.balance * fx.mid(a.currency, core.business_date())) AS balance_pln, avg(COALESCE(a.interest_rate, p.interest_rate)) AS avg_rate
                FROM core.accounts a JOIN core.products p ON p.code=a.product_code JOIN core.account_balances b ON b.account_id=a.id
                WHERE a.kind='CUSTOMER' AND a.status<>'CLOSED' GROUP BY 1,2,3,4,5 ORDER BY balance_pln DESC"""),
                "maturing": db.all("""SELECT a.id, a.number, c.display_name AS customer, b.balance, a.currency, a.interest_rate, a.matures_on, a.maturity_action FROM core.accounts a
                    JOIN crm.customers c ON c.id=a.customer_id JOIN core.account_balances b ON b.account_id=a.id WHERE a.matures_on IS NOT NULL AND a.status='ACTIVE' ORDER BY a.matures_on LIMIT 50""")}


@router.post("", status_code=201)
def open_account(body: Open, ctx: Ctx = Depends(permit("accounts.operate"))):
    with ctx.tx() as db:
        d = body.model_dump()
        return service.open_account(db, d.pop("customer_id"), d.pop("product_code"), d.pop("currency"), **d, key=ctx.idem() if body.amount else None)


@router.get("/{account_id}")
def detail(account_id: int, ctx: Ctx = Depends(permit("accounts.view"))):
    with ctx.tx() as db:
        a = db.need("""SELECT a.*, p.name_en AS product_en, p.name_pl AS product_pl, p.family, COALESCE(a.interest_rate, p.interest_rate) AS effective_rate, c.display_name AS customer,
              c.kind AS customer_kind, br.name AS branch, b.balance, b.held, b.available,
              (SELECT COALESCE(sum(amount),0) FROM core.interest_accruals i WHERE i.account_id=a.id AND capitalised_by IS NULL) AS accrued_interest
            FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id JOIN crm.customers c ON c.id=a.customer_id LEFT JOIN core.products p ON p.code=a.product_code
            LEFT JOIN org.branches br ON br.id=a.branch_id WHERE a.id=%s""", (account_id,))
        a["holders"] = db.all("SELECT h.customer_id, h.role, c.display_name FROM core.account_holders h JOIN crm.customers c ON c.id=h.customer_id WHERE account_id=%s", (account_id,))
        a["holds"] = db.all("SELECT * FROM core.holds WHERE account_id=%s ORDER BY id DESC LIMIT 50", (account_id,))
        a["cards"] = db.all("SELECT id, kind, last4, embossed_name, expires_on, status, daily_limit FROM core.cards WHERE account_id=%s", (account_id,))
        a["statements"] = db.all("SELECT * FROM core.statements WHERE account_id=%s ORDER BY number DESC LIMIT 24", (account_id,))
        a["history"] = db.all("""SELECT DISTINCT ON (booking_date) booking_date AS date, balance_after AS balance FROM core.entries WHERE account_id=%s ORDER BY booking_date, id DESC""", (account_id,))
        return a


@router.get("/{account_id}/transactions")
def transactions(account_id: int, q: str = "", date_from: date | None = None, date_to: date | None = None, limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("accounts.view"))):
    with ctx.tx() as db:
        return service.transactions(db, account_id, date_from=date_from, date_to=date_to, q=q, limit=limit, offset=offset)


def statement_response(s: dict, fmt: str, locale: str):
    if fmt == "csv":
        return Response(service.as_csv(s, locale), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{s["account"]["number"]}_{s["period_to"]}.csv"'})
    if fmt == "mt940":
        return Response(service.as_mt940(s), media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{s["account"]["number"]}_{s["period_to"]}.sta"'})
    return s


@router.get("/{account_id}/statement")
def statement(account_id: int, period_from: date, period_to: date, format: str = "json", ctx: Ctx = Depends(permit("accounts.view"))):
    with ctx.tx() as db:
        return statement_response(service.make_statement(db, account_id, period_from, period_to), format, ctx.user.locale)


@router.post("/{account_id}/cash")
def cash(account_id: int, body: Cash, ctx: Ctx = Depends(permit("accounts.operate"))):
    with ctx.tx() as db:
        text = body.description or ("Wpłata gotówkowa" if body.direction == "DEPOSIT" else "Wypłata gotówkowa")
        return service.cash(db, account_id, body.direction, body.amount, text, ctx.idem())


@router.post("/{account_id}/restrictions")
def restrict(account_id: int, body: Restriction, ctx: Ctx = Depends(permit("accounts.restrict"))):
    with ctx.tx() as db:
        return service.restrict(db, account_id, body.block_debit, body.block_credit, body.reason)


@router.post("/{account_id}/holds", status_code=201)
def hold(account_id: int, body: Hold, ctx: Ctx = Depends(permit("accounts.restrict"))):
    with ctx.tx() as db:
        return service.place_hold(db, account_id, body.amount, body.reason, body.reference)


@router.post("/holds/{hold_id}/release")
def release(hold_id: int, ctx: Ctx = Depends(permit("accounts.restrict"))):
    with ctx.tx() as db:
        return service.release_hold(db, hold_id)


@router.post("/{account_id}/close")
def close(account_id: int, body: Close, ctx: Ctx = Depends(permit("accounts.operate"))):
    with ctx.tx() as db:
        return service.close_account(db, account_id, body.payout_account_id)


@router.post("/{account_id}/cards", status_code=201)
def order_card(account_id: int, body: CardOrder, ctx: Ctx = Depends(permit("accounts.operate"))):
    with ctx.tx() as db:
        return service.order_card(db, account_id, body.customer_id)


@router.post("/credit-cards", status_code=202)
def credit_card(body: CreditCard, ctx: Ctx = Depends(permit("lending.originate"))):
    with ctx.tx() as db:
        return service.request_credit_card(db, body.customer_id, body.limit)


@router.post("/cards/{card_id}/authorise")
def authorise(card_id: int, body: Authorisation, ctx: Ctx = Depends(permit("payments.operate"))):
    """Sandbox entry point of the card scheme adapter."""
    with ctx.tx() as db:
        return service.authorise_card(db, card_id, body.merchant, body.mcc, body.amount, body.channel, ctx.idem())


@router.post("/cards/{card_id}/{action}")
def card_action(card_id: int, action: str, ctx: Ctx = Depends(permit("accounts.operate", "accounts.restrict"))):
    with ctx.tx() as db:
        return service.move_card(db, card_id, action)

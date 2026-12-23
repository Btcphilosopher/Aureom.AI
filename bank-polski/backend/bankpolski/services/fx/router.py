import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator

from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from ...shared.web import Where, page
from . import service

router = APIRouter(prefix="/fx", tags=["Foreign Exchange"])
CCY = Field(pattern="^[A-Z]{3}$")


class Quote(BaseModel):
    sell_currency: str = CCY
    buy_currency: str = CCY
    sell_amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)
    buy_amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)

    @model_validator(mode="after")
    def one_amount(self):
        if (self.sell_amount is None) == (self.buy_amount is None):
            raise ValueError("give exactly one of sell_amount and buy_amount")
        return self


class Execute(BaseModel):
    quote_id: uuid.UUID
    sell_account_id: int
    buy_account_id: int


class Forward(BaseModel):
    sell_account_id: int
    buy_account_id: int
    sell_amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    value_date: date


class Interbank(BaseModel):
    sell_currency: str = CCY
    buy_currency: str = CCY
    buy_amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)


class Margin(BaseModel):
    customer_spread: Decimal = Field(ge=0, le=Decimal("0.1"))
    treasury_spread: Decimal = Field(ge=0, le=Decimal("0.05"))


@router.get("/rates")
def rates(ctx: Ctx = Depends(permit("fx.view"))):
    with ctx.tx() as db:
        rows = db.all("""SELECT c.code AS currency, c.name_en, c.name_pl, r.mid, r.rate_date, r.source, p.mid AS previous, m.customer_spread, m.treasury_spread, m.interest_rate,
              r.mid*(1-m.customer_spread) AS customer_buy, r.mid*(1+m.customer_spread) AS customer_sell, r.mid*(1-m.treasury_spread) AS treasury_bid, r.mid*(1+m.treasury_spread) AS treasury_ask
            FROM core.currencies c JOIN fx.margins m ON m.currency=c.code
            JOIN LATERAL (SELECT * FROM fx.rates WHERE currency=c.code AND rate_date <= core.business_date() ORDER BY rate_date DESC LIMIT 1) r ON true
            LEFT JOIN LATERAL (SELECT mid FROM fx.rates WHERE currency=c.code AND rate_date < r.rate_date ORDER BY rate_date DESC LIMIT 1) p ON true
            ORDER BY array_position(ARRAY['EUR','USD','GBP','CHF','JPY','SEK','NOK','DKK'], c.code::text) NULLS LAST, c.code""")
        if ctx.user.kind == "CUSTOMER":  # treasury prices are internal
            for r in rows:
                for k in ("treasury_spread", "treasury_bid", "treasury_ask", "customer_spread", "interest_rate"):
                    r.pop(k)
        return rows


@router.get("/history")
def history(currency: str, days: int = 120, ctx: Ctx = Depends(permit("fx.view"))):
    with ctx.tx() as db:
        return db.all("SELECT rate_date AS date, mid FROM fx.rates WHERE currency=%s AND rate_date > core.business_date() - %s AND rate_date <= core.business_date() ORDER BY 1", (currency, min(days, 1500)))


@router.get("/positions")
def positions(ctx: Ctx = Depends(permit("treasury.view", "risk.view"))):
    with ctx.tx(readonly=True) as db:
        return service.positions(db)


@router.post("/quotes", status_code=201)
def quote(body: Quote, ctx: Ctx = Depends(permit("fx.deal", "portal.pay"))):
    with ctx.tx() as db:
        q = service.quote(db, **body.model_dump())
        if ctx.user.kind == "CUSTOMER":
            q.pop("margin_pln")
        return q


@router.post("/deals", status_code=201)
def execute(body: Execute, ctx: Ctx = Depends(permit("fx.deal", "portal.pay"))):
    with ctx.tx() as db:
        d = service.execute_quote(db, body.quote_id, body.sell_account_id, body.buy_account_id, ctx.user.customer_id)
        if ctx.user.kind == "CUSTOMER":
            d.pop("margin_pln")
        return d


@router.post("/forwards", status_code=201)
def forward(body: Forward, ctx: Ctx = Depends(permit("fx.deal"))):
    with ctx.tx() as db:
        return service.book_forward(db, body.sell_account_id, body.buy_account_id, body.sell_amount, body.value_date)


@router.post("/interbank", status_code=201)
def interbank(body: Interbank, ctx: Ctx = Depends(permit("treasury.deal", step_up=True))):
    if body.sell_currency == body.buy_currency:
        raise DomainError("VALIDATION", field="buy_currency")
    with ctx.tx() as db:
        return service.interbank_deal(db, body.sell_currency, body.buy_currency, body.buy_amount, ctx.idem())


@router.get("/forward-points")
def forward_points(sell: str, buy: str, ctx: Ctx = Depends(permit("fx.view"))):
    with ctx.tx() as db:
        spot = service.cross(db, sell, buy)
        return {"spot": spot, "points": [{"days": d, "rate": service.forward_rate(db, sell, buy, db.today + timedelta(days=d))} for d in (30, 90, 180, 365)]}


@router.get("/deals")
def deals(kind: str = "", status: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("fx.deal", "treasury.view", "fx.manage"))):
    w = Where().add("d.kind=%s", kind).add("d.status=%s", status)
    with ctx.tx() as db:
        return page(db, "d.*, c.display_name AS customer", "fx.deals d LEFT JOIN crm.customers c ON c.id=d.customer_id", w, "d.id DESC", limit, offset)


@router.put("/margins/{currency}")
def set_margin(currency: str, body: Margin, ctx: Ctx = Depends(permit("fx.manage"))):
    with ctx.tx() as db:
        before = db.need("SELECT * FROM fx.margins WHERE currency=%s FOR UPDATE", (currency,))
        db.exec("UPDATE fx.margins SET customer_spread=%s, treasury_spread=%s WHERE currency=%s", (body.customer_spread, body.treasury_spread, currency))
        db.audit("fx.margin_changed", "currency", currency, before={k: before[k] for k in ("customer_spread", "treasury_spread")}, after=body.model_dump())
        return {"currency": currency, **body.model_dump()}


@router.post("/rates/load")
def load(ctx: Ctx = Depends(permit("fx.manage"))):
    with ctx.tx() as db:
        try:
            r = service.load_rates(db, db.today)
        except OSError as exc:
            raise DomainError("RATE_UNAVAILABLE") from exc
        db.audit("fx.rates_loaded", "rates", db.today, **r)
        return r

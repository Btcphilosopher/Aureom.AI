from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from ...shared.web import Where, page
from . import bondmath, service

router = APIRouter(prefix="/investments", tags=["Investment Banking"])


class Trade(BaseModel):
    portfolio_id: int
    security_id: int
    side: str = Field(pattern="^(BUY|SELL)$")
    quantity: Decimal = Field(gt=0, max_digits=16, decimal_places=4)
    price: Decimal | None = Field(default=None, gt=0)


class Bond(BaseModel):
    settle: date | None = None
    maturity: date
    coupon: float = Field(ge=0, le=1)
    frequency: int = Field(default=2)
    ytm: float | None = Field(default=None, gt=-0.5, lt=5)
    clean: float | None = Field(default=None, gt=0, lt=1000)


class Issuance(BaseModel):
    issuer_id: int
    name: str = Field(min_length=4, max_length=120)
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    target: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    face_value: Decimal = Field(default=Decimal(1000), gt=0)
    coupon: Decimal = Field(gt=0, le=Decimal("0.3"))
    term_years: int = Field(ge=1, le=30)


class Order(BaseModel):
    account_id: int
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    limit_coupon: Decimal | None = Field(default=None, ge=0, le=Decimal("0.3"))


class Research(BaseModel):
    security_id: int | None = None
    title: str = Field(min_length=5, max_length=200)
    body: str = Field(min_length=20, max_length=20000)
    rating: str = Field(pattern="^(OVERWEIGHT|NEUTRAL|UNDERWEIGHT)$")
    target_price: Decimal | None = Field(default=None, gt=0)


@router.get("/securities")
def securities(kind: str = "", q: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("invest.view"))):
    w = Where().add("s.kind=%s", kind).add("(s.name ILIKE %s OR s.isin ILIKE %s OR s.ticker ILIKE %s)", f"%{q}%" if q else "")
    with ctx.tx() as db:
        r = page(db, "s.*, p.price, p.price_date", "invest.securities s LEFT JOIN LATERAL (SELECT price, price_date FROM invest.prices x WHERE x.security_id=s.id AND price_date <= core.business_date() ORDER BY price_date DESC LIMIT 1) p ON true", w, "s.kind, s.maturity, s.ticker", limit, offset)
        for s in r["items"]:
            if s["price"]:
                s.update(service.analytics(s, s["price"], db.today))
        return r


@router.get("/securities/{security_id}/prices")
def prices(security_id: int, days: int = 180, ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx() as db:
        return db.all("SELECT price_date AS date, price FROM invest.prices WHERE security_id=%s AND price_date > core.business_date() - %s ORDER BY 1", (security_id, min(days, 2000)))


@router.post("/bond-calculator")
def bond_calculator(body: Bond, ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx() as db:
        settle = body.settle or db.today
    if body.maturity <= settle or body.frequency not in (0, 1, 2, 4) or (body.ytm is None) == (body.clean is None):
        raise DomainError("VALIDATION", field="maturity")
    y = body.ytm if body.ytm is not None else bondmath.yield_to_maturity(settle, body.maturity, body.coupon, body.frequency, body.clean)
    r = bondmath.price(settle, body.maturity, body.coupon, body.frequency, y)
    r["curve"] = [{"ytm": max(y + s / 10000, -0.4), "clean": bondmath.price(settle, body.maturity, body.coupon, body.frequency, max(y + s / 10000, -0.4))["clean"]} for s in range(-300, 301, 50)]
    return r


@router.get("/portfolios")
def portfolios(ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx(readonly=True) as db:
        out = []
        for p in db.all("SELECT * FROM invest.portfolios ORDER BY id"):
            pos = service.positions(db, p["id"])
            out.append({**p, "positions": len(pos), "market_value_pln": sum((x["market_value_pln"] for x in pos), Decimal(0)), "unrealised_pln": sum((round(x["unrealised"] * x["mid"], 2) for x in pos), Decimal(0))})
        return out


@router.get("/portfolios/{portfolio_id}")
def portfolio(portfolio_id: int, days: int = 180, ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx(readonly=True) as db:
        return {**service.performance(db, portfolio_id, days), "positions": service.positions(db, portfolio_id)}


@router.get("/trades")
def trades(status: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx() as db:
        return page(db, "t.*, s.ticker, s.name, s.isin, s.currency, p.code AS portfolio", "invest.trades t JOIN invest.securities s ON s.id=t.security_id JOIN invest.portfolios p ON p.id=t.portfolio_id", Where().add("t.status=%s", status), "t.id DESC", limit, offset)


@router.post("/trades", status_code=202)
def trade(body: Trade, ctx: Ctx = Depends(permit("invest.trade"))):
    with ctx.tx() as db:
        return service.propose_trade(db, **body.model_dump())


@router.get("/issuances")
def issuances(ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx() as db:
        rows = db.all("""SELECT i.*, c.display_name AS issuer, s.isin, (SELECT COALESCE(sum(amount),0) FROM invest.orders o WHERE o.issuance_id=i.id) AS demand FROM invest.issuances i
            JOIN crm.customers c ON c.id=i.issuer_id LEFT JOIN invest.securities s ON s.id=i.security_id ORDER BY i.id DESC""")
        for r in rows:
            r["orders"] = db.all("SELECT * FROM invest.orders WHERE issuance_id=%s ORDER BY amount DESC", (r["id"],))
        return rows


@router.post("/issuances", status_code=201)
def create_issuance(body: Issuance, ctx: Ctx = Depends(permit("invest.trade"))):
    with ctx.tx() as db:
        return service.create_issuance(db, body.model_dump())


@router.post("/issuances/{issuance_id}/orders", status_code=201)
def order(issuance_id: int, body: Order, ctx: Ctx = Depends(permit("invest.trade"))):
    with ctx.tx() as db:
        return service.place_order(db, issuance_id, body.account_id, body.amount, body.limit_coupon)


@router.post("/issuances/{issuance_id}/allocate", status_code=202)
def allocate(issuance_id: int, ctx: Ctx = Depends(permit("invest.trade"))):
    with ctx.tx() as db:
        return service.allocate(db, issuance_id)


@router.get("/research")
def research(ctx: Ctx = Depends(permit("invest.view"))):
    with ctx.tx() as db:
        return db.all("SELECT r.*, s.ticker, s.name AS security, u.display_name AS author FROM invest.research r LEFT JOIN invest.securities s ON s.id=r.security_id LEFT JOIN iam.users u ON u.id=r.author_id ORDER BY published_on DESC, id DESC LIMIT 100")


@router.post("/research", status_code=201)
def publish(body: Research, ctx: Ctx = Depends(permit("invest.research"))):
    with ctx.tx() as db:
        r = db.insert("invest.research", **body.model_dump(), author_id=ctx.user.user_id, published_on=db.today)
        db.audit("research.published", "research", r["id"], rating=body.rating)
        return r

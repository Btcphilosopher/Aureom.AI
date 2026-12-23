from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator

from ...shared.auth import Ctx, permit
from ...shared.web import Where, page
from ..risk import engine
from . import service

router = APIRouter(prefix="/treasury", tags=["Treasury"])


class Deal(BaseModel):
    kind: str = Field(pattern="^(MM_PLACEMENT|MM_BORROWING|NBP_BILL|IRS)$")
    counterparty_id: int
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    notional: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    rate: Decimal = Field(ge=Decimal("-0.02"), le=Decimal("0.5"))
    floating_index: str | None = Field(default=None, pattern="^(WIBOR3M|WIBOR6M|POLSTR|EURIBOR3M)$")
    pay_fixed: bool | None = None
    start_date: date
    maturity_date: date

    @model_validator(mode="after")
    def swap_fields(self):
        if self.kind == "IRS" and (self.floating_index is None or self.pay_fixed is None):
            raise ValueError("a swap needs floating_index and pay_fixed")
        if self.maturity_date <= self.start_date:
            raise ValueError("maturity must follow the start date")
        return self


class Scenario(BaseModel):
    rate_bp: float = Field(default=0, ge=-500, le=1000)
    fx_pct: float = Field(default=0, ge=-60, le=100)
    runoff_pct: float = Field(default=0, ge=0, le=80)


@router.get("/overview")
def overview(ctx: Ctx = Depends(permit("treasury.view"))):
    with ctx.tx(readonly=True) as db:
        return {**service.overview(db), "liquidity": engine.liquidity(db), "maturities": service.next_maturities(db),
                "history": db.all("""SELECT snapshot_date AS date, sum(balance_pln) FILTER (WHERE gl_code IN ('2010','2020','2030','2040','2050')) AS deposits,
                    sum(balance_pln) FILTER (WHERE gl_code IN ('1210','1220','1230','1240','1250','1260')) AS loans, sum(balance_pln) FILTER (WHERE gl_code IN ('1010','1020','1110','1130')) AS cash
                    FROM accounting.daily_balances WHERE snapshot_date > core.business_date() - 150 GROUP BY 1 ORDER BY 1""")}


@router.get("/ladder")
def ladder(behavioural: bool = True, ctx: Ctx = Depends(permit("treasury.view", "risk.view"))):
    with ctx.tx(readonly=True) as db:
        return service.ladder(db, behavioural)


@router.get("/deals")
def deals(status: str = "", kind: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("treasury.view"))):
    w = Where().add("d.status=%s", status).add("d.kind=%s", kind)
    with ctx.tx() as db:
        return page(db, "d.*, c.name AS counterparty, c.rating", "treasury.deals d JOIN treasury.counterparties c ON c.id=d.counterparty_id", w, "d.id DESC", limit, offset)


@router.post("/deals", status_code=202)
def create_deal(body: Deal, ctx: Ctx = Depends(permit("treasury.deal"))):
    with ctx.tx() as db:
        return service.propose(db, body.model_dump())


@router.get("/counterparties")
def counterparties(ctx: Ctx = Depends(permit("treasury.view", "risk.view"))):
    with ctx.tx() as db:
        return service.counterparty_use(db)


@router.get("/curves")
def curves(ctx: Ctx = Depends(permit("treasury.view", "invest.view"))):
    with ctx.tx() as db:
        return db.all("SELECT c.* FROM treasury.curves c JOIN (SELECT curve, max(curve_date) AS d FROM treasury.curves GROUP BY 1) m ON m.curve=c.curve AND m.d=c.curve_date ORDER BY curve, tenor_days")


@router.get("/interest-rate-risk")
def irr(ctx: Ctx = Depends(permit("treasury.view", "risk.view"))):
    with ctx.tx(readonly=True) as db:
        return engine.interest_rate_risk(db)


@router.post("/scenario")
def scenario(body: Scenario, ctx: Ctx = Depends(permit("treasury.view"))):
    with ctx.tx(readonly=True) as db:
        return service.run_scenario(db, body.rate_bp, body.fx_pct, body.runoff_pct)

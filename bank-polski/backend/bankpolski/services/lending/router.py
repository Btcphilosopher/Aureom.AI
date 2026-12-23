from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator

from ...shared.auth import Ctx, permit
from ...shared.web import Where, page
from . import amortisation, service

router = APIRouter(prefix="/lending", tags=["Lending"])
Amount = Field(gt=0, max_digits=18, decimal_places=2)
Zero = Field(default=Decimal(0), ge=0, max_digits=18, decimal_places=2)


class Application(BaseModel):
    customer_id: int
    product_code: str
    amount: Decimal = Amount
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")
    term_months: int = Field(ge=1, le=420)
    repayment_type: str = Field(default="ANNUITY", pattern="^(ANNUITY|DECREASING|BULLET)$")
    grace_months: int = Field(default=0, ge=0, le=60)
    settlement_account_id: int
    purpose: str = Field(min_length=3, max_length=500)
    monthly_income: Decimal = Zero
    monthly_obligations: Decimal = Zero
    annual_cash_flow: Decimal = Zero
    annual_debt_service: Decimal = Zero
    collateral_type: str | None = Field(default=None, pattern="^(RESIDENTIAL|COMMERCIAL_PROPERTY|EQUIPMENT|RECEIVABLES|CASH|LAND)$")
    collateral_value: Decimal = Zero
    collateral_ref: str | None = None


class Calculator(BaseModel):
    property_value: Decimal = Amount
    down_payment: Decimal = Zero
    years: int = Field(ge=1, le=35)
    margin: Decimal = Field(ge=0, le=Decimal("0.2"))
    base_rate: Decimal | None = Field(default=None, ge=0, le=Decimal("0.3"))
    repayment_type: str = Field(default="ANNUITY", pattern="^(ANNUITY|DECREASING)$")
    monthly_income: Decimal | None = Field(default=None, gt=0)
    monthly_obligations: Decimal = Zero

    @model_validator(mode="after")
    def positive_loan(self):
        if self.down_payment >= self.property_value:
            raise ValueError("the down payment must be smaller than the property value")
        return self


class LoanSchedule(BaseModel):
    principal: Decimal = Amount
    annual_rate: Decimal = Field(ge=0, le=1)
    term_months: int = Field(ge=1, le=420)
    repayment_type: str = Field(default="ANNUITY", pattern="^(ANNUITY|DECREASING|BULLET)$")
    grace_months: int = Field(default=0, ge=0)
    fee: Decimal = Zero


class Prepayment(BaseModel):
    amount: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=2)


class Drawdown(BaseModel):
    amount: Decimal = Amount


class Reason(BaseModel):
    reason: str = Field(min_length=10, max_length=1000)


@router.get("/products")
def products(ctx: Ctx = Depends(permit("lending.view", "portal.view"))):
    with ctx.tx() as db:
        rows = db.all("SELECT * FROM lending.products ORDER BY segment, code")
        for r in rows:
            r["base_rate"] = service.index_rate(db, r["base_index"])
        return rows


@router.post("/calculator/mortgage")
def mortgage(body: Calculator, ctx: Ctx = Depends(permit("lending.view", "portal.view"))):
    with ctx.tx() as db:
        base = body.base_rate if body.base_rate is not None else service.index_rate(db, "WIBOR3M")
        return {"base_rate": base, **amortisation.mortgage(body.property_value, body.down_payment, body.years, base, body.margin, body.repayment_type, db.today, body.monthly_income, body.monthly_obligations)}


@router.post("/calculator/schedule")
def loan_schedule(body: LoanSchedule, ctx: Ctx = Depends(permit("lending.view", "portal.view"))):
    with ctx.tx() as db:
        rows = amortisation.schedule(body.principal, body.annual_rate, body.term_months, body.repayment_type, db.today, body.grace_months)
        return {"schedule": rows, "summary": amortisation.summary(rows), "apr": amortisation.apr(body.principal, body.fee, rows)}


@router.get("/applications")
def applications(status: str = "", product: str = "", q: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("lending.view"))):
    w = Where().add("a.status=%s", status).add("a.product_code=%s", product).add("(c.display_name ILIKE %s OR a.reference ILIKE %s)", f"%{q}%" if q else "")
    with ctx.tx() as db:
        return page(db, """a.*, c.display_name AS customer, p.name_en AS product_en, p.name_pl AS product_pl, s.score, s.rating, s.pd, s.recommendation""",
                    """lending.applications a JOIN crm.customers c ON c.id=a.customer_id JOIN lending.products p ON p.code=a.product_code
                    LEFT JOIN LATERAL (SELECT * FROM lending.assessments x WHERE x.application_id=a.id ORDER BY id DESC LIMIT 1) s ON true""", w, "a.id DESC", limit, offset)


@router.post("/applications", status_code=201)
def apply(body: Application, ctx: Ctx = Depends(permit("lending.originate"))):
    with ctx.tx() as db:
        return service.apply(db, body.model_dump())


@router.get("/applications/{application_id}")
def application(application_id: int, ctx: Ctx = Depends(permit("lending.view"))):
    with ctx.tx() as db:
        a = db.need("""SELECT a.*, c.display_name AS customer, c.kind AS customer_kind, p.name_en AS product_en, p.name_pl AS product_pl FROM lending.applications a
            JOIN crm.customers c ON c.id=a.customer_id JOIN lending.products p ON p.code=a.product_code WHERE a.id=%s""", (application_id,))
        a["assessments"] = db.all("SELECT s.*, u.display_name AS analyst FROM lending.assessments s LEFT JOIN iam.users u ON u.id=s.created_by WHERE application_id=%s ORDER BY s.id DESC", (application_id,))
        a["loan_id"] = db.val("SELECT id FROM lending.loans WHERE application_id=%s", (application_id,))
        a["decision"] = db.one("""SELECT r.id, r.status, r.required, (SELECT COALESCE(json_agg(json_build_object('user', u.display_name, 'decision', v.decision, 'comment', v.comment, 'at', v.voted_at)), '[]')
            FROM iam.approval_votes v JOIN iam.users u ON u.id=v.user_id WHERE v.request_id=r.id) AS votes FROM iam.approval_requests r
            WHERE r.operation='lending.decision' AND r.entity_id=%s ORDER BY r.id DESC LIMIT 1""", (str(application_id),))
        return a


@router.post("/applications/{application_id}/assess", status_code=201)
def assess(application_id: int, ctx: Ctx = Depends(permit("lending.assess"))):
    with ctx.tx() as db:
        return service.assess(db, application_id)


@router.post("/applications/{application_id}/submit", status_code=202)
def submit(application_id: int, ctx: Ctx = Depends(permit("lending.assess"))):
    with ctx.tx() as db:
        return service.submit_for_decision(db, application_id)


@router.post("/applications/{application_id}/disburse", status_code=201)
def disburse(application_id: int, ctx: Ctx = Depends(permit("lending.service", step_up=True))):
    with ctx.tx() as db:
        return service.disburse(db, application_id)


@router.get("/loans")
def loans(q: str = "", segment: str = "", status: str = "ACTIVE", arrears: bool = False, stage: int | None = None, limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("lending.view"))):
    w = Where(*(["l.days_past_due > 0"] if arrears else [])).add("p.segment=%s", segment).add("l.status=%s", status).add("l.stage=%s", stage).add("(c.display_name ILIKE %s OR l.number ILIKE %s)", f"%{q}%" if q else "")
    with ctx.tx() as db:
        return page(db, """l.id, l.number, l.product_code, p.name_en AS product_en, p.name_pl AS product_pl, p.segment, l.principal, l.currency, l.annual_rate, l.base_index, l.start_date, l.maturity_date, l.status,
              l.days_past_due, l.stage, l.current_pd, l.collateral_value, c.id AS customer_id, c.display_name AS customer, b.balance AS outstanding,
              (SELECT COALESCE(sum(principal+interest-paid_principal-paid_interest),0) FROM lending.schedule s WHERE s.loan_id=l.id AND s.status<>'PAID' AND s.due_date <= core.business_date()) AS overdue_amount,
              (SELECT min(due_date) FROM lending.schedule s WHERE s.loan_id=l.id AND s.status<>'PAID') AS next_due""",
                    "lending.loans l JOIN crm.customers c ON c.id=l.customer_id JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id",
                    w, "l.days_past_due DESC, l.id DESC" if arrears else "l.id DESC", limit, offset)


@router.get("/portfolio")
def portfolio(ctx: Ctx = Depends(permit("lending.view"))):
    with ctx.tx(readonly=True) as db:
        pln = "b.balance * fx.mid(l.currency, core.business_date())"
        base = "FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id WHERE l.status='ACTIVE'"
        return {"by_product": db.all(f"SELECT p.code, p.name_en, p.name_pl, p.segment, count(*) AS loans, sum({pln}) AS outstanding, sum({pln}*l.annual_rate)/NULLIF(sum({pln}),0) AS avg_rate {base} GROUP BY 1,2,3,4 ORDER BY outstanding DESC"),
                "by_stage": db.all(f"SELECT l.stage, count(*) AS loans, sum({pln}) AS outstanding {base} GROUP BY 1 ORDER BY 1"),
                "arrears": db.all(f"""SELECT CASE WHEN days_past_due=0 THEN '0' WHEN days_past_due<=30 THEN '1-30' WHEN days_past_due<=60 THEN '31-60' WHEN days_past_due<=90 THEN '61-90' ELSE '90+' END AS bucket,
                    count(*) AS loans, sum({pln}) AS outstanding {base} GROUP BY 1 ORDER BY 1"""),
                "repayments": db.all("""SELECT to_char(due_date,'YYYY-MM') AS month, sum((s.principal-s.paid_principal)*fx.mid(l.currency, core.business_date())) AS principal, sum((s.interest-s.paid_interest)*fx.mid(l.currency, core.business_date())) AS interest
                    FROM lending.schedule s JOIN lending.loans l ON l.id=s.loan_id WHERE l.status='ACTIVE' AND s.status<>'PAID' AND due_date BETWEEN core.business_date() AND core.business_date()+365 GROUP BY 1 ORDER BY 1"""),
                "totals": db.one(f"SELECT count(*) AS loans, sum({pln}) AS outstanding, sum({pln}) FILTER (WHERE l.stage=3) AS npl, sum({pln}*l.annual_rate)/NULLIF(sum({pln}),0) AS avg_rate {base}"),
                "allowance": db.val("SELECT COALESCE(sum(b.credit_total-b.debit_total),0) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code='1290'")}


@router.get("/loans/{loan_id}")
def loan(loan_id: int, ctx: Ctx = Depends(permit("lending.view"))):
    with ctx.tx() as db:
        r = db.need("""SELECT l.*, c.display_name AS customer, p.name_en AS product_en, p.name_pl AS product_pl, p.revolving, b.balance AS outstanding, b.available AS undrawn, a.number AS settlement_account
            FROM lending.loans l JOIN crm.customers c ON c.id=l.customer_id JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id
            JOIN core.accounts a ON a.id=l.settlement_account_id WHERE l.id=%s""", (loan_id,))
        r["schedule"] = db.all("SELECT * FROM lending.schedule WHERE loan_id=%s ORDER BY no", (loan_id,))
        r["provisions"] = db.all("SELECT * FROM lending.provisions WHERE loan_id=%s ORDER BY run_date DESC LIMIT 24", (loan_id,))
        return r


@router.post("/loans/{loan_id}/prepay")
def prepay(loan_id: int, body: Prepayment, ctx: Ctx = Depends(permit("lending.service"))):
    with ctx.tx() as db:
        return service.prepay(db, loan_id, body.amount, ctx.idem())


@router.post("/loans/{loan_id}/draw")
def draw(loan_id: int, body: Drawdown, ctx: Ctx = Depends(permit("lending.service"))):
    with ctx.tx() as db:
        return service.draw(db, loan_id, body.amount, ctx.idem())


@router.post("/loans/{loan_id}/write-off", status_code=202)
def write_off(loan_id: int, body: Reason, ctx: Ctx = Depends(permit("lending.service"))):
    with ctx.tx() as db:
        return service.request_write_off(db, loan_id, body.reason)

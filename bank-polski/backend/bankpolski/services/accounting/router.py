from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.config import settings
from ...shared.errors import DomainError
from ...shared.validators import validate_nip
from ...shared.web import Where, page
from . import service, statements

router = APIRouter(prefix="/accounting", tags=["Accounting"])


class Entry(BaseModel):
    gl_code: str = Field(pattern=r"^\d{4}$")
    side: str = Field(pattern="^[DC]$")
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    currency: str = Field(default="PLN", pattern="^[A-Z]{3}$")


class Adjustment(BaseModel):
    reason: str = Field(min_length=10, max_length=280)
    entries: list[Entry] = []
    reverses: int | None = None


class Invoice(BaseModel):
    kind: str = Field(pattern="^(PAYABLE|RECEIVABLE)$")
    number: str = Field(min_length=1, max_length=60)
    party: str = Field(min_length=2, max_length=140)
    party_nip: str
    gl_code: str = Field(pattern=r"^\d{4}$")
    net: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    vat: Decimal = Field(default=Decimal(0), ge=0, max_digits=18, decimal_places=2)
    issued_on: date
    due_on: date
    description: str = Field(min_length=3, max_length=280)


class StatementLine(BaseModel):
    amount: Decimal = Field(max_digits=18, decimal_places=2)
    reference: str = Field(min_length=1, max_length=60)
    description: str | None = None


class Statement(BaseModel):
    account_id: int
    statement_date: date
    closing: Decimal
    lines: list[StatementLine] = Field(max_length=20000)


class Explanation(BaseModel):
    note: str = Field(min_length=5, max_length=500)


@router.get("/chart")
def chart(ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return db.all("SELECT * FROM core.gl_accounts ORDER BY code")


@router.get("/trial-balance")
def trial_balance(on: date | None = None, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx(readonly=True) as db:
        return statements.trial_balance(db, on)


@router.get("/balance-sheet")
def balance_sheet(on: date | None = None, compare: date | None = None, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx(readonly=True) as db:
        return {"current": statements.balance_sheet(db, on), "previous": statements.balance_sheet(db, compare) if compare else None}


@router.get("/income-statement")
def income_statement(date_from: date, date_to: date, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx(readonly=True) as db:
        span = date_to - date_from
        return {"current": statements.income_statement(db, date_from, date_to), "previous": statements.income_statement(db, date_from - span - timedelta(1), date_from - timedelta(1))}


@router.get("/cash-flow")
def cash_flow(date_from: date, date_to: date, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx(readonly=True) as db:
        return statements.cash_flow(db, date_from, date_to)


@router.get("/ledger/{gl_code}")
def ledger(gl_code: str, currency: str = "PLN", date_from: date | None = None, date_to: date | None = None, limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("accounting.view"))):
    w = Where().add("a.gl_code=%s", gl_code).add("a.currency=%s", currency).add("e.booking_date >= %s", date_from).add("e.booking_date <= %s", date_to)
    with ctx.tx() as db:
        return page(db, "e.id, j.id AS journal_id, j.txn_id, j.kind, j.description, j.reference, e.booking_date, e.side, e.amount, e.currency, e.fx_rate, e.amount_pln, a.number AS account, j.audit_ref",
                    "core.entries e JOIN core.journals j ON j.id=e.journal_id JOIN core.accounts a ON a.id=e.account_id", w, "e.id DESC", limit, offset)


@router.get("/adjustments")
def adjustments(ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return db.all("""SELECT a.*, u.display_name AS prepared_by, j.txn_id, r.txn_id AS reverses_txn FROM accounting.adjustments a JOIN iam.users u ON u.id=a.created_by LEFT JOIN core.journals j ON j.id=a.journal_id
            LEFT JOIN core.journals r ON r.id=a.reverses ORDER BY a.id DESC LIMIT 200""")


@router.post("/adjustments", status_code=202)
def adjust(body: Adjustment, ctx: Ctx = Depends(permit("accounting.post"))):
    with ctx.tx() as db:
        return service.propose_adjustment(db, body.reason, [e.model_dump() for e in body.entries], body.reverses)


@router.get("/invoices")
def invoices(kind: str = "", status: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return page(db, "i.*, i.status='POSTED' AND i.due_on < core.business_date() AS overdue", "accounting.invoices i", Where().add("i.kind=%s", kind).add("i.status=%s", status), "i.status='PAID', i.due_on", limit, offset)


@router.post("/invoices", status_code=202)
def register(body: Invoice, ctx: Ctx = Depends(permit("accounting.post"))):
    with ctx.tx() as db:
        return service.register_invoice(db, {**body.model_dump(), "party_nip": validate_nip(body.party_nip)})


@router.post("/invoices/{invoice_id}/settle")
def settle(invoice_id: int, ctx: Ctx = Depends(permit("accounting.approve"))):
    with ctx.tx() as db:
        return service.settle_invoice(db, invoice_id)


@router.get("/reconciliations")
def reconciliations(ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return {"accounts": db.all("""SELECT a.id, a.number, a.currency, a.name, (SELECT COALESCE(sum(debit_total-credit_total),0) FROM core.balances b WHERE b.account_id=a.id) AS balance
                    FROM core.accounts a WHERE a.gl_code IN ('1020','1110') AND a.kind='INTERNAL' AND EXISTS(SELECT 1 FROM core.balances b WHERE b.account_id=a.id) ORDER BY a.number"""),
                "statements": db.all("""SELECT s.*, a.number AS account, a.currency, (SELECT count(*) FROM accounting.statement_lines l WHERE l.statement_id=s.id) AS lines,
                    (SELECT count(*) FROM accounting.statement_lines l WHERE l.statement_id=s.id AND l.status='UNMATCHED') AS unmatched FROM accounting.external_statements s JOIN core.accounts a ON a.id=s.account_id ORDER BY s.id DESC LIMIT 100""")}


@router.get("/reconciliations/{statement_id}")
def reconciliation(statement_id: int, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return service.reconciliation(db, statement_id)


@router.post("/reconciliations", status_code=201)
def import_statement(body: Statement, ctx: Ctx = Depends(permit("accounting.post"))):
    with ctx.tx() as db:
        return service.import_statement(db, body.account_id, body.statement_date, body.closing, [x.model_dump() for x in body.lines])


@router.post("/reconciliations/sandbox/{account_id}/{day}", status_code=201)
def sandbox_statement(account_id: int, day: date, ctx: Ctx = Depends(permit("accounting.post"))):
    if settings().is_production:
        raise DomainError("NOT_FOUND")
    with ctx.tx() as db:
        return service.sandbox_statement(db, account_id, day)


@router.post("/reconciliations/lines/{line_id}/explain")
def explain(line_id: int, body: Explanation, ctx: Ctx = Depends(permit("accounting.post"))):
    with ctx.tx() as db:
        r = db.need("UPDATE accounting.statement_lines SET status='EXPLAINED', note=%s WHERE id=%s AND status='UNMATCHED' RETURNING *", (body.note, line_id))
        db.audit("reconciliation.explained", "statement_line", line_id, note=body.note)
        return r


@router.get("/periods")
def periods(ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return db.all("SELECT p.*, u.display_name AS closed_by_name FROM accounting.periods p LEFT JOIN iam.users u ON u.id=p.closed_by ORDER BY starts_on DESC")


@router.get("/periods/{period_id}/checks")
def checks(period_id: int, ctx: Ctx = Depends(permit("accounting.view"))):
    with ctx.tx() as db:
        return service.close_checks(db, db.need("SELECT * FROM accounting.periods WHERE id=%s", (period_id,)))


@router.post("/periods/{period_id}/close", status_code=202)
def close(period_id: int, ctx: Ctx = Depends(permit("accounting.close", step_up=True))):
    with ctx.tx() as db:
        return service.request_close(db, period_id)

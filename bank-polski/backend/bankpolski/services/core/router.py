from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared.auth import Ctx, permit
from ...shared.config import settings
from ...shared.web import Where, page
from ..accounting.service import propose_adjustment
from . import eod

router = APIRouter(prefix="/core", tags=["Core Banking"])


class Reason(BaseModel):
    reason: str = Field(min_length=10, max_length=280)


@router.get("/state")
def state(ctx: Ctx = Depends(permit())):
    with ctx.tx() as db:
        return {**db.one("SELECT business_date, phase, updated_at FROM core.system_state"), "environment": settings().env, "payment_rails": settings().payment_rails, "market_data": settings().market_data,
                "bank": {"name": settings().bank_name, "bic": settings().bank_bic}, "currencies": db.all("SELECT * FROM core.currencies ORDER BY array_position(ARRAY['PLN','EUR','USD','GBP','CHF'], code::text) NULLS LAST, code")}


@router.get("/journals")
def journals(q: str = "", kind: str = "", source: str = "", date_from: date | None = None, date_to: date | None = None, limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("accounting.view", "audit.view"))):
    w = (Where().add("j.kind=%s", kind).add("j.source_service=%s", source).add("j.booking_date >= %s", date_from).add("j.booking_date <= %s", date_to)
         .add("(j.txn_id = %s OR j.reference = %s OR j.description ILIKE '%%' || %s || '%%')", q))
    with ctx.tx() as db:
        return page(db, """j.id, j.txn_id, j.kind, j.description, j.booking_date, j.value_date, j.reference, j.source_service, j.audit_ref, j.reversal_of, j.created_at, u.display_name AS author,
            (SELECT sum(amount_pln) FROM core.entries e WHERE e.journal_id=j.id AND side='D') AS amount_pln, EXISTS(SELECT 1 FROM core.journals r WHERE r.reversal_of=j.id) AS reversed""",
                    "core.journals j LEFT JOIN iam.users u ON u.id=j.created_by", w, "j.id DESC", limit, offset)


@router.get("/journals/{journal_id}")
def journal(journal_id: int, ctx: Ctx = Depends(permit("accounting.view", "audit.view", "accounts.view"))):
    with ctx.tx() as db:
        j = db.need("SELECT j.*, u.display_name AS author, r.txn_id AS reverses, (SELECT txn_id FROM core.journals x WHERE x.reversal_of=j.id) AS reversed_by FROM core.journals j LEFT JOIN iam.users u ON u.id=j.created_by LEFT JOIN core.journals r ON r.id=j.reversal_of WHERE j.id=%s", (journal_id,))
        j.pop("request_hash")
        j["entries"] = db.all("""SELECT e.line_no, e.side, e.amount, e.currency, e.fx_rate, e.amount_pln, e.balance_after, a.number AS account, a.gl_code, g.name_en AS gl_en, g.name_pl AS gl_pl FROM core.entries e
            JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code WHERE e.journal_id=%s ORDER BY e.line_no""", (journal_id,))
        return j


@router.post("/journals/{journal_id}/reverse", status_code=202)
def reverse(journal_id: int, body: Reason, ctx: Ctx = Depends(permit("accounting.post"))):
    """A posted journal is never edited: the correction is a compensating journal, posted after a second person approves it."""
    with ctx.tx() as db:
        return propose_adjustment(db, body.reason, [], journal_id)


@router.get("/integrity")
def integrity(ctx: Ctx = Depends(permit("accounting.view", "audit.view", "system.operate"))):
    """Consistency of the ledger. The Rust ledger-engine additionally recomputes every hash."""
    with ctx.tx(readonly=True) as db:
        return check_integrity(db)


def check_integrity(db) -> dict:
    checks = [
        {"check": "JOURNALS_BALANCED", "failures": db.val("SELECT count(*) FROM (SELECT 1 FROM core.entries GROUP BY journal_id, currency HAVING sum(CASE side WHEN 'D' THEN amount ELSE -amount END) <> 0) x")},
        {"check": "BALANCES_MATCH_ENTRIES", "failures": db.val("""SELECT count(*) FROM (SELECT account_id, sum(amount) FILTER (WHERE side='D') AS d, sum(amount) FILTER (WHERE side='C') AS c FROM core.entries GROUP BY 1) e
            FULL JOIN (SELECT account_id, sum(debit_total) AS d, sum(credit_total) AS c FROM core.balances GROUP BY 1) b USING (account_id) WHERE COALESCE(e.d,0) <> COALESCE(b.d,0) OR COALESCE(e.c,0) <> COALESCE(b.c,0)""")},
        {"check": "SEALS_CONTIGUOUS", "failures": db.val("SELECT count(*) FROM (SELECT prev_hash, lag(seal_hash, 1, repeat('0',64)) OVER (ORDER BY id) AS expected FROM core.ledger_seals) x WHERE prev_hash <> expected")},
        {"check": "SEAL_HASHES", "failures": db.val("""SELECT count(*) FROM core.ledger_seals s WHERE s.seal_hash <> (SELECT encode(sha256(convert_to(s.prev_hash || string_agg(j.content_hash, '' ORDER BY j.id), 'UTF8')), 'hex') FROM core.journals j WHERE j.id BETWEEN s.from_journal AND s.to_journal)""")},
        {"check": "LOANS_MATCH_SCHEDULE", "failures": db.val("""SELECT count(*) FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id
            WHERE l.status='ACTIVE' AND NOT p.revolving AND b.balance <> (SELECT sum(principal-paid_principal) FROM lending.schedule s WHERE s.loan_id=l.id)""")},
        {"check": "SETTLED_PAYMENTS_POSTED", "failures": db.val("SELECT count(*) FROM payments.payments WHERE status IN ('ACCEPTED','SENT','SETTLED') AND journal_id IS NULL")},
        {"check": "TRANSIT_MATCHES_PAYMENTS", "failures": db.val("""SELECT count(*) FROM (SELECT a.currency, sum(b.credit_total-b.debit_total) AS v FROM core.accounts a JOIN core.balances b ON b.account_id=a.id WHERE a.gl_code='2210' GROUP BY 1) t
            FULL JOIN (SELECT currency, sum(v) AS v FROM (SELECT currency, amount AS v FROM payments.payments WHERE status IN ('ACCEPTED','SENT') AND direction='OUT'
              UNION ALL SELECT currency, amount FROM core.card_transactions c WHERE status='APPROVED' AND NOT EXISTS (SELECT 1 FROM core.eod_runs r WHERE r.step='cards' AND r.status='DONE' AND r.business_date=c.booked_on)) u GROUP BY 1) p USING (currency)
            WHERE COALESCE(t.v,0) <> COALESCE(p.v,0)""")},
    ]
    seal = db.one("SELECT * FROM core.ledger_seals ORDER BY id DESC LIMIT 1")
    return {"ok": not any(c["failures"] for c in checks), "checks": checks, "journals": db.val("SELECT count(*) FROM core.journals"), "entries": db.val("SELECT count(*) FROM core.entries"), "last_seal": seal,
            "unsealed": db.val("SELECT count(*) FROM core.journals WHERE id > %s", (seal["to_journal"] if seal else 0,))}


@router.get("/eod")
def eod_status(days: int = 5, ctx: Ctx = Depends(permit("system.operate", "accounting.view", "audit.view"))):
    with ctx.tx() as db:
        return {"state": db.one("SELECT business_date, phase FROM core.system_state"), "month_end": eod.is_month_end(db),
                "runs": db.all("SELECT business_date, step, status, result, started_at, finished_at FROM core.eod_runs WHERE business_date > core.business_date() - %s::int ORDER BY business_date DESC, finished_at", (min(days, 60),))}


@router.post("/eod/run")
def run_eod(ctx: Ctx = Depends(permit("system.operate", step_up=True))):
    return eod.run(ctx.user)

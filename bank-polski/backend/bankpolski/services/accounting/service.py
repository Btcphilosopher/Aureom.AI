"""Manual entries, payables and receivables, reconciliation and period close."""
from datetime import timedelta
from decimal import Decimal

from psycopg.types.json import Json

from ...shared import approvals, ledger
from ...shared.calendar import is_business_day, month_end
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import cr, dr, gl, post
from ...shared.money import rnd
from . import statements

D = Decimal


# ── manual adjustments ──
def propose_adjustment(db: Db, reason: str, entries: list[dict], reverses: int | None) -> dict:
    if reverses:
        j = db.need("SELECT id, txn_id, reversal_of FROM core.journals WHERE id=%s", (reverses,))
        if j["reversal_of"]:
            raise DomainError("CANNOT_REVERSE_REVERSAL")
        entries, amount = [], db.val("SELECT COALESCE(sum(amount_pln),0) FROM core.entries WHERE journal_id=%s AND side='D'", (reverses,))
    else:
        totals: dict[str, Decimal] = {}
        for e in entries:
            ledger.gl(db, e["gl_code"], e["currency"])  # customer and loan accounts cannot be adjusted by hand
            totals[e["currency"]] = totals.get(e["currency"], D(0)) + (e["amount"] if e["side"] == "D" else -e["amount"])
        if len(entries) < 2 or any(totals.values()):
            raise DomainError("UNBALANCED_JOURNAL")
        amount = sum((ledger.to_pln(db, e["amount"], e["currency"]) for e in entries if e["side"] == "D"), D(0))
    a = db.insert("accounting.adjustments", reason=reason, entries=[{**e, "amount": str(e["amount"])} for e in entries], reverses=reverses, created_by=db.user_id)
    approvals.request(db, "accounting.adjustment", "adjustment", a["id"], reason[:120], "accounting.approve", amount_pln=amount, payload={"entries": a["entries"], "reverses": reverses})
    db.audit("adjustment.proposed", "adjustment", a["id"], reason=reason, amount_pln=amount)
    return a


def _reject_adjustment(db: Db, req: dict, comment):
    db.exec("UPDATE accounting.adjustments SET status='REJECTED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("accounting.adjustment", on_reject=_reject_adjustment)
def _post_adjustment(db: Db, req: dict):
    a = db.need("SELECT * FROM accounting.adjustments WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    if a["reverses"]:
        j = ledger.reverse(db, a["reverses"], a["reason"])
    else:
        j = post(db, "ADJUSTMENT", a["reason"], [(dr if e["side"] == "D" else cr)(gl(db, e["gl_code"], e["currency"]), e["amount"], e["currency"]) for e in a["entries"]], f"adj:{a['id']}")
    db.exec("UPDATE accounting.adjustments SET status='POSTED', journal_id=%s WHERE id=%s", (j["id"], a["id"]))
    db.audit("adjustment.posted", "adjustment", a["id"], txn=j["txn_id"], prepared_by=a["created_by"])
    return {"txn_id": j["txn_id"]}


# ── invoices ──
def register_invoice(db: Db, d: dict) -> dict:
    g = db.need("SELECT type FROM core.gl_accounts WHERE code=%s", (d["gl_code"],))
    if (d["kind"] == "PAYABLE" and g["type"] not in ("EXPENSE", "ASSET")) or (d["kind"] == "RECEIVABLE" and g["type"] != "INCOME"):
        raise DomainError("VALIDATION", field="gl_code")
    i = db.insert("accounting.invoices", created_by=db.user_id, **d)
    approvals.request(db, "accounting.invoice", "invoice", i["id"], f"{d['kind']} {d['number']} · {d['party']} · {i['gross']} PLN", "accounting.approve", amount_pln=i["gross"])
    db.audit("invoice.registered", "invoice", i["id"], kind=d["kind"], gross=i["gross"])
    return i


def _reject_invoice(db: Db, req: dict, comment):
    db.exec("UPDATE accounting.invoices SET status='REJECTED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("accounting.invoice", on_reject=_reject_invoice)
def _post_invoice(db: Db, req: dict):
    i = db.need("SELECT * FROM accounting.invoices WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    # Financial services are VAT-exempt, so input VAT is not deductible and becomes part of the cost.
    if i["kind"] == "PAYABLE":
        entries = [dr(gl(db, i["gl_code"], "PLN"), i["gross"], "PLN"), cr(gl(db, "2330", "PLN"), i["gross"], "PLN")]
    else:
        entries = [dr(gl(db, "1420", "PLN"), i["gross"], "PLN"), cr(gl(db, i["gl_code"], "PLN"), i["net"], "PLN")] + ([cr(gl(db, "2330", "PLN"), i["vat"], "PLN")] if i["vat"] else [])
    j = post(db, "INVOICE", f"{i['number']} · {i['party']}", entries, f"inv:{i['id']}", reference=i["number"])
    db.exec("UPDATE accounting.invoices SET status='POSTED', journal_id=%s WHERE id=%s", (j["id"], i["id"]))


def settle_invoice(db: Db, invoice_id: int) -> dict:
    i = db.need("SELECT * FROM accounting.invoices WHERE id=%s FOR UPDATE", (invoice_id,))
    if i["status"] != "POSTED":
        raise DomainError("INVALID_STATE", status=i["status"])
    bank, sub = gl(db, "1020", "PLN"), gl(db, "2330" if i["kind"] == "PAYABLE" else "1420", "PLN")
    entries = [dr(sub, i["gross"], "PLN"), cr(bank, i["gross"], "PLN")] if i["kind"] == "PAYABLE" else [dr(bank, i["gross"], "PLN"), cr(sub, i["gross"], "PLN")]
    j = post(db, "INVOICE_SETTLEMENT", f"{i['number']} · {i['party']}", entries, f"invpay:{i['id']}", reference=i["number"])
    db.exec("UPDATE accounting.invoices SET status='PAID', paid_journal_id=%s WHERE id=%s", (j["id"], invoice_id))
    db.audit("invoice.settled", "invoice", invoice_id, txn=j["txn_id"])
    return {"status": "PAID", "txn_id": j["txn_id"]}


# ── reconciliation of the bank's own accounts ──
def import_statement(db: Db, account_id: int, statement_date, closing: Decimal, lines: list[dict]) -> dict:
    db.need("SELECT id FROM core.accounts WHERE id=%s AND kind='INTERNAL' AND gl_code IN ('1020','1110')", (account_id,))
    s = db.insert("accounting.external_statements", account_id=account_id, statement_date=statement_date, closing=closing, imported_by=db.user_id)
    db.many("INSERT INTO accounting.statement_lines(statement_id, amount, reference, description) VALUES (%s,%s,%s,%s)", [(s["id"], x["amount"], x["reference"], x.get("description")) for x in lines])
    db.audit("statement.imported", "external_statement", s["id"], lines=len(lines), closing=closing)
    return {**s, **match(db, s["id"])}


def match(db: Db, statement_id: int) -> dict:
    """Match by reference and exact amount; each ledger entry is used once."""
    s = db.need("SELECT * FROM accounting.external_statements WHERE id=%s", (statement_id,))
    n = 0
    for x in db.all("SELECT * FROM accounting.statement_lines WHERE statement_id=%s AND status='UNMATCHED' ORDER BY id FOR UPDATE", (statement_id,)):
        e = db.val("""SELECT e.id FROM core.entries e JOIN core.journals j ON j.id=e.journal_id WHERE e.account_id=%s AND e.amount=%s AND e.side=%s AND (j.txn_id=%s OR j.reference=%s)
            AND NOT EXISTS (SELECT 1 FROM accounting.statement_lines l WHERE l.matched_entry_id=e.id) ORDER BY e.id LIMIT 1""", (s["account_id"], abs(x["amount"]), "D" if x["amount"] > 0 else "C", x["reference"], x["reference"]))
        if e:
            db.exec("UPDATE accounting.statement_lines SET status='MATCHED', matched_entry_id=%s WHERE id=%s", (e, x["id"]))
            n += 1
    return {"matched": n, "unmatched": db.val("SELECT count(*) FROM accounting.statement_lines WHERE statement_id=%s AND status='UNMATCHED'", (statement_id,))}


def sandbox_statement(db: Db, account_id: int, day) -> dict:
    """Development only: build the statement NBP or a correspondent would send for a day, with one unknown item."""
    entries = db.all("SELECT e.side, e.amount, COALESCE(j.reference, j.txn_id) AS reference, j.description FROM core.entries e JOIN core.journals j ON j.id=e.journal_id WHERE e.account_id=%s AND e.booking_date=%s ORDER BY e.id", (account_id, day))
    lines = [{"amount": e["amount"] if e["side"] == "D" else -e["amount"], "reference": e["reference"], "description": e["description"][:100]} for e in entries]
    closing = db.val("SELECT COALESCE(sum(CASE side WHEN 'D' THEN amount ELSE -amount END),0) FROM core.entries WHERE account_id=%s AND booking_date <= %s", (account_id, day))
    lines.append({"amount": D("-12.50"), "reference": f"FEE{day:%y%m%d}", "description": "Opłata korespondenta"})
    return import_statement(db, account_id, day, closing - D("12.50"), lines)


def reconciliation(db: Db, statement_id: int) -> dict:
    s = db.need("SELECT s.*, a.number AS account, a.currency FROM accounting.external_statements s JOIN core.accounts a ON a.id=s.account_id WHERE s.id=%s", (statement_id,))
    book = db.val("SELECT COALESCE(sum(CASE side WHEN 'D' THEN amount ELSE -amount END),0) FROM core.entries WHERE account_id=%s AND booking_date <= %s", (s["account_id"], s["statement_date"]))
    lines = db.all("SELECT * FROM accounting.statement_lines WHERE statement_id=%s ORDER BY status='MATCHED', id", (statement_id,))
    return {**s, "ledger_balance": book, "difference": s["closing"] - book, "lines": lines, "unmatched": sum(x["status"] == "UNMATCHED" for x in lines)}


# ── period close ──
def close_checks(db: Db, period: dict) -> list[dict]:
    end = period["ends_on"]
    missing = [d for d in (period["starts_on"] + timedelta(n) for n in range((end - period["starts_on"]).days + 1))
               if is_business_day(d) and not db.val("SELECT 1 FROM accounting.daily_balances WHERE snapshot_date=%s", (d,)) and d >= (db.val("SELECT min(snapshot_date) FROM accounting.daily_balances") or d)]
    tb = statements.trial_balance(db, end)
    last = db.val("SELECT max(id) FROM core.journals WHERE booking_date <= %s", (end,)) or 0
    return [
        {"check": "PERIOD_ENDED", "passed": end < db.today},
        {"check": "ALL_DAYS_CLOSED", "passed": not missing, "missing": missing[:10]},
        {"check": "TRIAL_BALANCE", "passed": tb["balanced"]},
        {"check": "LEDGER_SEALED", "passed": (db.val("SELECT max(to_journal) FROM core.ledger_seals") or 0) >= last},
        {"check": "PROVISIONS_CALCULATED", "passed": bool(db.val("SELECT 1 FROM lending.provisions WHERE run_date BETWEEN %s AND %s LIMIT 1", (period["starts_on"], end))) or not db.val("SELECT 1 FROM lending.loans LIMIT 1")},
        {"check": "NO_OPEN_ADJUSTMENTS", "passed": not db.val("SELECT 1 FROM accounting.adjustments WHERE status='IN_APPROVAL' LIMIT 1")},
        {"check": "RECONCILIATIONS_CLEAR", "passed": not db.val("SELECT 1 FROM accounting.statement_lines l JOIN accounting.external_statements s ON s.id=l.statement_id WHERE l.status='UNMATCHED' AND s.statement_date BETWEEN %s AND %s LIMIT 1", (period["starts_on"], end))},
        {"check": "EARLIER_PERIODS_CLOSED", "passed": not db.val("SELECT 1 FROM accounting.periods WHERE status='OPEN' AND ends_on < %s LIMIT 1", (period["starts_on"],))},
    ]


def request_close(db: Db, period_id: int) -> dict:
    p = db.need("SELECT * FROM accounting.periods WHERE id=%s FOR UPDATE", (period_id,))
    if p["status"] == "CLOSED":
        raise DomainError("INVALID_STATE", status="CLOSED")
    checks = close_checks(db, p)
    if not all(c["passed"] for c in checks):
        raise DomainError("CLOSE_CHECKS_FAILED", failed=[c["check"] for c in checks if not c["passed"]])
    db.exec("UPDATE accounting.periods SET checklist=%s WHERE id=%s", (Json(checks), period_id))
    return approvals.request(db, "accounting.close_period", "period", period_id, f"Zamknięcie okresu {p['code']}", "accounting.approve")


@approvals.operation("accounting.close_period")
def _close(db: Db, req: dict):
    p = db.need("SELECT * FROM accounting.periods WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    if not all(c["passed"] for c in close_checks(db, p)):
        raise DomainError("CLOSE_CHECKS_FAILED")
    if p["ends_on"].month == 12:
        _close_year(db, p)
    db.exec("UPDATE accounting.periods SET status='CLOSED', closed_by=%s, closed_at=now() WHERE id=%s", (db.user_id, p["id"]))
    db.audit("period.closed", "period", p["id"], code=p["code"])


def _close_year(db: Db, p: dict):
    """Transfer the year's income and expense to retained earnings. Booked on the current business date with the year-end value date."""
    year = p["ends_on"].year
    entries, result = [], D(0)
    for r in db.all("""SELECT a.id, sum(CASE e.side WHEN 'D' THEN e.amount ELSE -e.amount END) AS net FROM core.entries e JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code
            WHERE g.type IN ('INCOME','EXPENSE') AND e.booking_date <= %s
            GROUP BY 1 HAVING sum(CASE e.side WHEN 'D' THEN e.amount ELSE -e.amount END) <> 0 ORDER BY 1""", (p["ends_on"],)):
        entries.append(cr(r["id"], r["net"], "PLN") if r["net"] > 0 else dr(r["id"], -r["net"], "PLN"))
        result -= r["net"]
    if result:
        entries.append(cr(gl(db, "3030", "PLN"), result, "PLN") if result > 0 else dr(gl(db, "3030", "PLN"), -result, "PLN"))
    if entries:
        post(db, "YEAR_END_CLOSE", f"Zamknięcie roku {year}", entries, f"yearend:{year}", value_date=p["ends_on"])


def ensure_period(db: Db, day):
    start = day.replace(day=1)
    db.exec("INSERT INTO accounting.periods(code, starts_on, ends_on) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (f"{start:%Y-%m}", start, month_end(start)))


# ── recurring month-end entries of the bank itself ──
def month_end_costs(db: Db) -> dict:
    """Depreciation (10-year straight line) and the banking levy (0.0366% a month on assets above PLN 4 billion)."""
    out = {}
    gross = db.val("SELECT COALESCE(sum(b.debit_total-b.credit_total),0) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code='1510'")
    dep = rnd(gross / 120)
    if dep:
        post(db, "DEPRECIATION", f"Amortyzacja {db.today:%m.%Y}", [dr(gl(db, "5230", "PLN"), dep, "PLN"), cr(gl(db, "1520", "PLN"), dep, "PLN")], f"dep:{db.today:%Y%m}")
        out["depreciation"] = dep
    levy = rnd(max(statements.balance_sheet(db)["total_assets"] - D(4_000_000_000), D(0)) * D("0.000366"))
    if levy:
        post(db, "LEVY", f"Podatek od niektórych instytucji finansowych {db.today:%m.%Y}", [dr(gl(db, "5240", "PLN"), levy, "PLN"), cr(gl(db, "2330", "PLN"), levy, "PLN")], f"levy:{db.today:%Y%m}")
        out["levy"] = levy
    first = db.today.replace(day=1)
    p = statements.income_statement(db, first, db.today)
    tax = rnd(max(p["profit_before_tax"], D(0)) * D("0.30"))  # CIT rate for banks from 2026
    if tax:
        post(db, "INCOME_TAX", f"Zaliczka CIT {db.today:%m.%Y}", [dr(gl(db, "5410", "PLN"), tax, "PLN"), cr(gl(db, "2340", "PLN"), tax, "PLN")], f"cit:{db.today:%Y%m}")
        out["income_tax"] = tax
    return out


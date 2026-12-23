"""Trade finance (letters of credit, guarantees, invoice financing), company cash view and merchant banking."""
from datetime import timedelta
from decimal import Decimal

from ...shared import approvals, ledger
from ...shared.db import Db
from ...shared.errors import DomainError, from_database
from ...shared.ledger import cr, dr, gl, leg, post
from ...shared.money import rnd
from ..compliance.service import require_verified
from ..treasury.service import nostro

D = Decimal
CONTINGENT = {"GUARANTEE": "9010", "LETTER_OF_CREDIT": "9020"}
PREFIX = {"GUARANTEE": "GW", "LETTER_OF_CREDIT": "LC", "INVOICE_FINANCING": "FK"}


def fee(t: dict, start) -> Decimal:
    """Guarantees and invoice financing are charged for time, letters of credit once."""
    years = D(1) if t["kind"] == "LETTER_OF_CREDIT" else D((t["expires_on"] - start).days) / 365
    return max(rnd(t["amount"] * t["fee_rate"] * years, t["currency"]), D(1))


def propose(db: Db, d: dict) -> dict:
    require_verified(db, d["customer_id"])
    a = db.need("SELECT a.currency, a.status, a.matures_on, c.kind, c.display_name FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id WHERE a.id=%s AND a.customer_id=%s AND a.kind='CUSTOMER'", (d["account_id"], d["customer_id"]))
    if a["kind"] != "COMPANY":
        raise DomainError("PRODUCT_NOT_AVAILABLE")
    if a["currency"] != d["currency"] or a["status"] != "ACTIVE" or a["matures_on"]:
        raise DomainError("CURRENCY_MISMATCH", account_currency=a["currency"])
    if d["expires_on"] <= db.today:
        raise DomainError("VALIDATION", field="expires_on")
    if (d["kind"] == "INVOICE_FINANCING") != bool(d.get("advance_pct")):
        raise DomainError("VALIDATION", field="advance_pct")
    if db.val("SELECT 1 FROM compliance.country_risk WHERE country=%s AND level='PROHIBITED'", (d["counterparty_country"],)):
        raise DomainError("COUNTRY_PROHIBITED", country=d["counterparty_country"])
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM corporate.trade_instruments")
    t = db.insert("corporate.trade_instruments", reference=f"{PREFIX[d['kind']]}/{db.today:%Y}/{n:05d}", status="IN_APPROVAL", created_by=db.user_id, **d)
    pln = ledger.to_pln(db, t["amount"], t["currency"])
    approvals.request(db, "corporate.trade", "trade_instrument", t["id"], f"{t['reference']} · {a['display_name']} → {t['counterparty']} · {t['amount']} {t['currency']}", "corporate.approve",
                      amount_pln=pln, payload={"kind": t["kind"], "expires_on": str(t["expires_on"])})
    db.audit("trade.proposed", "trade_instrument", t["id"], kind=t["kind"], amount=t["amount"], currency=t["currency"])
    return t


def _reject(db: Db, req: dict, comment):
    db.exec("UPDATE corporate.trade_instruments SET status='REJECTED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("corporate.trade", on_reject=_reject)
def _issue(db: Db, req: dict):
    t = db.need("SELECT * FROM corporate.trade_instruments WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    require_verified(db, t["customer_id"])
    ccy, charge = t["currency"], fee(t, db.today)
    if t["kind"] in CONTINGENT:
        entries = [dr(gl(db, CONTINGENT[t["kind"]], ccy), t["amount"], ccy), cr(gl(db, "9090", ccy), t["amount"], ccy)]
    else:
        advance = rnd(t["amount"] * t["advance_pct"], ccy)
        entries = [dr(gl(db, "1250", ccy), advance, ccy), cr(t["account_id"], advance, ccy)]
    entries += [dr(t["account_id"], charge, ccy), *leg(db, "C", "4150", charge, ccy)]
    j = post(db, "TRADE_FINANCE", f"{t['reference']} otwarcie", entries, f"trade-fin:{t['id']}:issue", reference=t["reference"])
    db.exec("UPDATE corporate.trade_instruments SET status='ISSUED', issued_on=%s, journal_id=%s WHERE id=%s", (db.today, j["id"], t["id"]))
    db.audit("trade.issued", "trade_instrument", t["id"], fee=charge, txn=j["txn_id"])


def present_documents(db: Db, instrument_id: int, note: str) -> dict:
    t = db.one("UPDATE corporate.trade_instruments SET status='DOCUMENTS_PRESENTED' WHERE id=%s AND status='ISSUED' AND kind IN ('LETTER_OF_CREDIT','GUARANTEE') RETURNING *", (instrument_id,))
    if not t:
        raise DomainError("INVALID_STATE")
    db.audit("trade.documents_presented", "trade_instrument", instrument_id, note=note)
    return t


def pay(db: Db, instrument_id: int) -> dict:
    """Honour a letter of credit or guarantee claim, or record that the debtor paid a financed invoice."""
    t = db.need("SELECT * FROM corporate.trade_instruments WHERE id=%s FOR UPDATE", (instrument_id,))
    ccy = t["currency"]
    if t["kind"] == "INVOICE_FINANCING":
        if t["status"] != "ISSUED":
            raise DomainError("INVALID_STATE", status=t["status"])
        advance = rnd(t["amount"] * t["advance_pct"], ccy)
        entries = [dr(nostro(db, ccy), t["amount"], ccy), cr(gl(db, "1250", ccy), advance, ccy)] + ([cr(t["account_id"], t["amount"] - advance, ccy)] if t["amount"] > advance else [])
    else:
        if t["status"] != "DOCUMENTS_PRESENTED":
            raise DomainError("INVALID_STATE", status=t["status"])
        entries = [dr(t["account_id"], t["amount"], ccy), cr(nostro(db, ccy), t["amount"], ccy), *_release(db, t)]
    j = post(db, "TRADE_FINANCE", f"{t['reference']} rozliczenie", entries, f"trade-fin:{t['id']}:pay", reference=t["reference"])
    t = db.one("UPDATE corporate.trade_instruments SET status='PAID' WHERE id=%s RETURNING *", (instrument_id,))
    db.audit("trade.paid", "trade_instrument", instrument_id, txn=j["txn_id"])
    return t


def _release(db: Db, t: dict) -> list[dict]:
    return [dr(gl(db, "9090", t["currency"]), t["amount"], t["currency"]), cr(gl(db, CONTINGENT[t["kind"]], t["currency"]), t["amount"], t["currency"])]


def expire_due(db: Db) -> dict:
    """End of day: release expired commitments; overdue financed invoices go back to the seller (recourse factoring)."""
    out = {"expired": 0, "recourse": 0, "overdue": 0}
    for t in db.all("SELECT * FROM corporate.trade_instruments WHERE status='ISSUED' AND expires_on < %s ORDER BY id FOR UPDATE", (db.today,)):
        ccy = t["currency"]
        if t["kind"] in CONTINGENT:
            post(db, "TRADE_FINANCE", f"{t['reference']} wygaśnięcie", _release(db, t), f"trade-fin:{t['id']}:expire", reference=t["reference"])
            out["expired"] += 1
        elif t["expires_on"] < db.today - timedelta(days=30):
            advance = rnd(t["amount"] * t["advance_pct"], ccy)
            try:
                with db.conn.transaction():
                    post(db, "TRADE_FINANCE", f"{t['reference']} regres", [dr(t["account_id"], advance, ccy), cr(gl(db, "1250", ccy), advance, ccy)], f"trade-fin:{t['id']}:recourse:{db.today}", reference=t["reference"])
            except Exception as exc:
                if from_database(exc) is None:
                    raise
                out["overdue"] += 1
                continue
            out["recourse"] += 1
        else:
            continue
        db.exec("UPDATE corporate.trade_instruments SET status='EXPIRED' WHERE id=%s", (t["id"],))
        db.audit("trade.expired", "trade_instrument", t["id"])
    return out


# ── company cash management ──
def dashboard(db: Db, customer_id: int, months: int = 4) -> dict:
    c = db.need("SELECT c.id, c.number, c.display_name, c.kyc_status, c.risk_class, co.* FROM crm.customers c JOIN crm.companies co ON co.customer_id=c.id WHERE c.id=%s", (customer_id,))
    accounts = db.all("""SELECT a.id, a.number, a.name, a.currency, a.matures_on, b.balance, b.available, round(b.balance*fx.mid(a.currency, core.business_date()),2) AS balance_pln
        FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id WHERE a.customer_id=%s AND a.kind='CUSTOMER' AND a.status<>'CLOSED' ORDER BY balance_pln DESC""", (customer_id,))
    # Transfers between the company's own accounts cancel out, so they do not inflate the cash flow.
    flow = db.all("""WITH j AS (SELECT e.journal_id, min(e.booking_date) AS d, sum(CASE e.side WHEN 'C' THEN e.amount_pln ELSE -e.amount_pln END) AS net FROM core.entries e JOIN core.accounts a ON a.id=e.account_id
              WHERE a.customer_id=%s AND a.kind='CUSTOMER' AND e.booking_date > core.business_date() - make_interval(months => %s) GROUP BY 1)
        SELECT date_trunc('week', d)::date AS week, COALESCE(sum(net) FILTER (WHERE net>0),0) AS inflow, COALESCE(-sum(net) FILTER (WHERE net<0),0) AS outflow, sum(net) AS net FROM j GROUP BY 1 ORDER BY 1""", (customer_id, months))
    by_kind = db.all("""SELECT j.kind, sum(CASE e.side WHEN 'C' THEN e.amount_pln ELSE -e.amount_pln END) AS net, count(*) AS n FROM core.entries e JOIN core.journals j ON j.id=e.journal_id JOIN core.accounts a ON a.id=e.account_id
        WHERE a.customer_id=%s AND a.kind='CUSTOMER' AND e.booking_date > core.business_date() - 90 GROUP BY 1 ORDER BY abs(sum(CASE e.side WHEN 'C' THEN e.amount_pln ELSE -e.amount_pln END)) DESC""", (customer_id,))
    statements = db.all("SELECT * FROM crm.financial_statements WHERE customer_id=%s ORDER BY fiscal_year DESC", (customer_id,))
    for s in statements:
        s["ebitda_margin"] = round(s["ebitda"] / s["revenue"], 4) if s["revenue"] else None
        s["debt_to_ebitda"] = round(s["total_debt"] / s["ebitda"], 2) if s["ebitda"] > 0 else None
        s["equity_ratio"] = round(s["equity"] / s["total_assets"], 4) if s["total_assets"] else None
        s["dscr"] = round(s["ebitda"] / s["debt_service"], 2) if s["debt_service"] else None
    facilities = db.all("""SELECT l.id, l.number, l.product_code, p.name_en, p.name_pl, p.revolving, l.currency, l.principal AS limit, b.balance AS drawn, CASE WHEN p.revolving THEN l.principal-b.balance ELSE 0 END AS available,
          l.annual_rate, l.maturity_date, l.stage, l.days_past_due, l.collateral_type, l.collateral_value FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id
        WHERE l.customer_id=%s AND l.status='ACTIVE' ORDER BY l.id""", (customer_id,))
    trade = db.all("SELECT * FROM corporate.trade_instruments WHERE customer_id=%s ORDER BY id DESC LIMIT 50", (customer_id,))
    ahead = db.one("""SELECT COALESCE((SELECT sum((s.principal+s.interest-s.paid_principal-s.paid_interest)*fx.mid(l.currency,core.business_date())) FROM lending.schedule s JOIN lending.loans l ON l.id=s.loan_id
              WHERE l.customer_id=%(c)s AND l.status='ACTIVE' AND s.status<>'PAID' AND s.due_date <= core.business_date()+30),0) AS instalments,
          COALESCE((SELECT sum(p.amount*fx.mid(p.currency,core.business_date())) FROM payments.payments p JOIN core.accounts a ON a.id=p.debtor_account_id WHERE a.customer_id=%(c)s AND p.status IN ('SCHEDULED','PENDING_APPROVAL','HELD') AND p.execute_on <= core.business_date()+30),0) AS payments""", {"c": customer_id})
    total = sum((a["balance_pln"] for a in accounts), D(0))
    return {"company": c, "accounts": accounts, "total_pln": total, "cash_flow": flow, "by_kind": by_kind, "statements": statements, "facilities": facilities, "trade": trade,
            "forecast_30d": {**ahead, "projected_pln": total - ahead["instalments"] - ahead["payments"]},
            "policies": db.all("SELECT from_amount_pln, approvals FROM payments.approval_policies WHERE customer_id=%s ORDER BY 1", (customer_id,)),
            "signatories": db.all("SELECT u.id, u.display_name, ARRAY(SELECT role_code FROM iam.user_roles r WHERE r.user_id=u.id) AS roles FROM iam.users u WHERE u.customer_id=%s AND u.status='ACTIVE'", (customer_id,)),
            "pending": db.all("SELECT id, title, amount_pln, required, requested_at FROM iam.approval_requests WHERE scope='CUSTOMER' AND customer_id=%s AND status='PENDING' ORDER BY id DESC", (customer_id,)),
            "mandates": db.all("SELECT * FROM corporate.merchant_mandates WHERE customer_id=%s ORDER BY id DESC", (customer_id,))}


# ── merchant banking ──
STAGES = ["ORIGINATION", "DUE_DILIGENCE", "DEAL_STRUCTURING", "EXECUTION", "CLOSED"]


def move_mandate(db: Db, mandate_id: int, stage: str, may_close: bool) -> dict:
    m = db.need("SELECT * FROM corporate.merchant_mandates WHERE id=%s FOR UPDATE", (mandate_id,))
    if m["stage"] in ("CLOSED", "ABANDONED") or (stage != "ABANDONED" and STAGES.index(stage) != STAGES.index(m["stage"]) + 1):
        raise DomainError("INVALID_STATE", status=m["stage"])
    if stage == "CLOSED":  # the success fee is earned on closing
        if not may_close:
            raise DomainError("FORBIDDEN", required=["corporate.approve"])
        a = db.need("SELECT id FROM core.accounts WHERE customer_id=%s AND kind='CUSTOMER' AND currency='PLN' AND status='ACTIVE' AND matures_on IS NULL ORDER BY id LIMIT 1", (m["customer_id"],))
        amount = rnd(m["value_pln"] * m["fee_pct"])
        post(db, "ADVISORY_FEE", f"Prowizja: {m['title']}", [dr(a["id"], amount, "PLN"), cr(gl(db, "4140", "PLN"), amount, "PLN")], f"mandate:{mandate_id}")
    db.audit("mandate.moved", "merchant_mandate", mandate_id, before=m["stage"], after=stage)
    return db.one("UPDATE corporate.merchant_mandates SET stage=%s, probability=%s WHERE id=%s RETURNING *", (stage, {"DUE_DILIGENCE": 0.4, "DEAL_STRUCTURING": 0.6, "EXECUTION": 0.85, "CLOSED": 1, "ABANDONED": 0}[stage], mandate_id))

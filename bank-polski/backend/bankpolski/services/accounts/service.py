"""Customer accounts: opening, cash, interest, statements, restrictions, closure and cards."""
import csv
import io
import secrets
from datetime import date, timedelta
from decimal import Decimal

from ...shared import approvals, ledger
from ...shared.calendar import add_months
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import cr, dr, gl, leg, post
from ...shared.money import rnd, round_up
from ...shared.validators import own_iban
from ..compliance.service import require_verified

INTEREST_TAX = Decimal("0.19")  # withholding tax on interest paid to individuals (Art. 30a PIT Act)


def new_account(db: Db, customer: dict, product: dict, currency: str, name: str | None = None, **extra) -> dict:
    seq = db.val("SELECT nextval('core.account_number_seq')")
    loan = product["family"] == "CREDIT_CARD"
    a = db.insert("core.accounts", number=f"KK{seq:010d}" if loan else own_iban(seq, customer["branch_id"] % 1000), kind="LOAN" if loan else "CUSTOMER",
                  gl_code=product["gl_code"], product_code=product["code"], currency=currency, normal_side="D" if loan else "C", customer_id=customer["id"],
                  branch_id=customer["branch_id"], name=name or product["name_pl"], opened_on=db.today, created_by=db.user_id, **extra)
    db.insert("core.account_holders", account_id=a["id"], customer_id=customer["id"], role="OWNER")
    return a


def open_account(db: Db, customer_id: int, product_code: str, currency: str = "PLN", *, name=None, co_holders=(), funding_account_id=None,
                 amount: Decimal | None = None, maturity_action="PAY_OUT", key: str | None = None) -> dict:
    require_verified(db, customer_id)
    c = db.need("SELECT id, kind, branch_id, display_name FROM crm.customers WHERE id=%s", (customer_id,))
    p = db.need("SELECT * FROM core.products WHERE code=%s AND active", (product_code,))
    if p["audience"] not in ("BOTH", c["kind"]) or p["family"] == "CREDIT_CARD":
        raise DomainError("PRODUCT_NOT_AVAILABLE")
    if (currency == "PLN") == ("WALUTOW" in product_code):
        raise DomainError("PRODUCT_NOT_AVAILABLE", currency=currency)
    extra = {}
    if p["family"] == "TERM_DEPOSIT":
        if not amount or not funding_account_id:
            raise DomainError("VALIDATION", field="amount")
        if amount < p["min_opening"]:
            raise DomainError("BELOW_MINIMUM", minimum=p["min_opening"])
        extra = {"matures_on": add_months(db.today, p["term_months"]), "maturity_action": maturity_action, "payout_account_id": funding_account_id,
                 "interest_rate": p["interest_rate"]}  # the rate is fixed for the term
    a = new_account(db, c, p, currency, name, **extra)
    for other in co_holders:
        if other == customer_id:
            continue
        require_verified(db, other)
        db.insert("core.account_holders", account_id=a["id"], customer_id=other, role="JOINT_OWNER")
    if amount and funding_account_id:
        own_account(db, funding_account_id, customer_id)
        post(db, "DEPOSIT_OPENING", f"Otwarcie: {p['name_pl']}", [dr(funding_account_id, amount, currency), cr(a["id"], amount, currency)],
             key or f"open:{a['id']}", reference=a["number"])
    db.audit("account.opened", "account", a["id"], number=a["number"], product=product_code, currency=currency, joint=list(co_holders))
    db.emit("account.opened", a["id"], number=a["number"])
    return a


def own_account(db: Db, account_id: int, customer_id: int) -> dict:
    return db.need("""SELECT a.* FROM core.accounts a JOIN core.account_holders h ON h.account_id=a.id WHERE a.id=%s AND h.customer_id=%s""", (account_id, customer_id))


def cash(db: Db, account_id: int, direction: str, amount: Decimal, description: str, key: str) -> dict:
    a = db.need("SELECT * FROM core.accounts WHERE id=%s AND kind='CUSTOMER'", (account_id,))
    vault = gl(db, "1010", a["currency"])
    if direction == "DEPOSIT":
        entries = [dr(vault, amount, a["currency"]), cr(account_id, amount, a["currency"])]
    else:
        require_verified(db, a["customer_id"])
        if db.val("SELECT COALESCE(sum(debit_total-credit_total),0) FROM core.balances WHERE account_id=%s", (vault,)) < amount:
            raise DomainError("INSUFFICIENT_FUNDS", account="1010")
        entries = [dr(account_id, amount, a["currency"]), cr(vault, amount, a["currency"])]
    j = post(db, f"CASH_{direction}", description, entries, key, reference=a["number"])
    db.audit("account.cash", "account", account_id, direction=direction, amount=amount, txn=j["txn_id"])
    return j


# ── interest ──
def accrue_deposits(db: Db, until: date) -> dict:
    """One set-based statement accrues every interest-bearing deposit (actual/365) for each calendar day before the next business day."""
    rows = db.all("""WITH ins AS (
          INSERT INTO core.interest_accruals(account_id, accrual_date, balance, annual_rate, amount)
          SELECT a.id, d::date, b.balance, COALESCE(a.interest_rate, p.interest_rate), b.balance * COALESCE(a.interest_rate, p.interest_rate) / 365
          FROM core.accounts a JOIN core.products p ON p.code=a.product_code JOIN core.account_balances b ON b.account_id=a.id
          CROSS JOIN generate_series(%(d)s::date, %(u)s::date - 1, interval '1 day') d
          WHERE a.kind='CUSTOMER' AND a.status<>'CLOSED' AND b.balance > 0 AND COALESCE(a.interest_rate, p.interest_rate) > 0
          ON CONFLICT DO NOTHING RETURNING account_id, amount)
        SELECT a.currency, count(*) AS n, sum(ins.amount) AS total FROM ins JOIN core.accounts a ON a.id=ins.account_id GROUP BY 1""", {"d": db.today, "u": until})
    for r in rows:
        ledger.accrue(db, "deposits", "5010", "2310", r["currency"], r["total"], f"Odsetki naliczone od depozytów {db.today}", f"accr:dep:{r['currency']}:{db.today}")
    return {"accounts": sum(r["n"] for r in rows)}


def capitalise(db: Db, account_id: int, reason: str = "Kapitalizacja odsetek") -> dict | None:
    """Pay accrued interest to the account and withhold tax for individuals."""
    a = db.need("SELECT a.*, c.kind AS customer_kind FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id WHERE a.id=%s", (account_id,))
    total = db.val("SELECT COALESCE(sum(amount),0) FROM core.interest_accruals WHERE account_id=%s AND capitalised_by IS NULL", (account_id,))
    gross = rnd(total, a["currency"])
    if gross <= 0:
        return None
    tax = round_up(gross * INTEREST_TAX, a["currency"]) if a["customer_kind"] == "INDIVIDUAL" else Decimal(0)
    entries = [dr(gl(db, "2310", a["currency"]), gross, a["currency"]), cr(account_id, gross, a["currency"])]
    if tax:
        entries += [dr(account_id, tax, a["currency"]), cr(gl(db, "2320", a["currency"]), tax, a["currency"])]
    j = post(db, "INTEREST", reason, entries, f"cap:{account_id}:{db.today}", force=True)
    db.exec("UPDATE core.interest_accruals SET capitalised_by=%s WHERE account_id=%s AND capitalised_by IS NULL", (j["id"], account_id))
    return {"gross": gross, "tax": tax, "net": gross - tax, "journal": j["txn_id"]}


def capitalise_all(db: Db) -> dict:
    ids = db.all("""SELECT DISTINCT i.account_id FROM core.interest_accruals i JOIN core.accounts a ON a.id=i.account_id JOIN core.products p ON p.code=a.product_code
        WHERE i.capitalised_by IS NULL AND p.family<>'TERM_DEPOSIT' AND a.status<>'CLOSED' ORDER BY 1""")
    return {"accounts": sum(1 for r in ids if capitalise(db, r["account_id"]))}


def mature_deposits(db: Db) -> dict:
    n = 0
    for a in db.all("SELECT * FROM core.accounts WHERE matures_on <= %s AND status='ACTIVE' AND kind='CUSTOMER' ORDER BY id FOR UPDATE", (db.today,)):
        capitalise(db, a["id"], "Odsetki od lokaty")
        if a["maturity_action"] == "ROLL_OVER":
            p = db.one("SELECT term_months, interest_rate FROM core.products WHERE code=%s", (a["product_code"],))
            db.exec("UPDATE core.accounts SET matures_on=%s, interest_rate=%s WHERE id=%s", (add_months(db.today, p["term_months"]), p["interest_rate"], a["id"]))
            db.audit("deposit.rolled_over", "account", a["id"], rate=p["interest_rate"])
        else:
            bal = ledger.balance(db, a["id"])["balance"]
            if bal:
                post(db, "DEPOSIT_MATURITY", "Zwrot lokaty terminowej", [dr(a["id"], bal, a["currency"]), cr(a["payout_account_id"], bal, a["currency"])],
                     f"mature:{a['id']}:{db.today}", force=True)
            db.exec("UPDATE core.accounts SET status='CLOSED', closed_on=%s WHERE id=%s", (db.today, a["id"]))
            db.audit("deposit.matured", "account", a["id"], paid_out=bal)
        n += 1
    return {"matured": n}


def monthly_fees(db: Db) -> dict:
    rows = db.all("""SELECT a.id, a.currency, p.monthly_fee, b.available FROM core.accounts a JOIN core.products p ON p.code=a.product_code
        JOIN core.account_balances b ON b.account_id=a.id WHERE a.kind='CUSTOMER' AND a.status='ACTIVE' AND p.monthly_fee > 0 AND a.opened_on < %s ORDER BY a.id""", (db.today,))
    n = 0
    for r in rows:
        fee = rnd(r["monthly_fee"] / ledger.mid(db, r["currency"]), r["currency"])
        if r["available"] >= fee:
            post(db, "FEE", "Opłata za prowadzenie rachunku", [dr(r["id"], fee, r["currency"]), *leg(db, "C", "4120", fee, r["currency"])], f"fee:{r['id']}:{db.today:%Y%m}", force=True)
            n += 1
    return {"charged": n}


# ── restrictions and closure ──
def restrict(db: Db, account_id: int, debit: bool, credit: bool, reason: str) -> dict:
    """Adding a block takes effect at once. Lifting one needs a second person."""
    a = db.need("SELECT * FROM core.accounts WHERE id=%s AND kind='CUSTOMER' FOR UPDATE", (account_id,))
    if a["status"] == "CLOSED":
        raise DomainError("ACCOUNT_CLOSED")
    if (a["block_debit"] and not debit) or (a["block_credit"] and not credit):
        return approvals.request(db, "accounts.unblock", "account", account_id, f"{a['number']}: {reason}", "accounts.approve",
                                 payload={"debit": debit, "credit": credit, "reason": reason})
    db.exec("UPDATE core.accounts SET block_debit=%s, block_credit=%s WHERE id=%s", (debit, credit, account_id))
    db.audit("account.blocked", "account", account_id, debit=debit, credit=credit, reason=reason)
    return {"block_debit": debit, "block_credit": credit}


@approvals.operation("accounts.unblock")
def _unblock(db: Db, req: dict):
    p = req["payload"]
    db.exec("UPDATE core.accounts SET block_debit=%s, block_credit=%s WHERE id=%s", (p["debit"], p["credit"], int(req["entity_id"])))
    db.audit("account.unblocked", "account", req["entity_id"], **p)


def place_hold(db: Db, account_id: int, amount: Decimal, reason: str, reference: str | None) -> dict:
    db.need("SELECT id FROM core.accounts WHERE id=%s AND kind='CUSTOMER' AND status<>'CLOSED' FOR UPDATE", (account_id,))
    if ledger.balance(db, account_id)["available"] < amount:
        raise DomainError("INSUFFICIENT_FUNDS")
    h = db.insert("core.holds", account_id=account_id, amount=amount, reason=reason, reference=reference, created_by=db.user_id)
    db.audit("hold.placed", "account", account_id, hold=h["id"], amount=amount, reason=reason)
    return h


def release_hold(db: Db, hold_id: int) -> dict:
    h = db.need("UPDATE core.holds SET status='RELEASED', released_at=now() WHERE id=%s AND status='ACTIVE' RETURNING *", (hold_id,))
    db.audit("hold.released", "account", h["account_id"], hold=hold_id)
    return h


def close_account(db: Db, account_id: int, payout_account_id: int | None) -> dict:
    a = db.need("SELECT * FROM core.accounts WHERE id=%s AND kind='CUSTOMER' FOR UPDATE", (account_id,))
    if a["status"] == "CLOSED":
        raise DomainError("ACCOUNT_CLOSED")
    if a["block_debit"] or a["block_credit"]:
        raise DomainError("ACCOUNT_BLOCKED")
    if a["matures_on"] and a["matures_on"] > db.today:  # breaking a term deposit forfeits the interest accrued so far
        lost = db.val("SELECT COALESCE(sum(amount),0) FROM core.interest_accruals WHERE account_id=%s AND capitalised_by IS NULL", (account_id,))
        ledger.accrue(db, "deposits", "5010", "2310", a["currency"], -lost, "Zerwanie lokaty - storno odsetek", f"break:{account_id}")
        db.exec("UPDATE core.interest_accruals SET amount=0 WHERE account_id=%s AND capitalised_by IS NULL", (account_id,))
    else:
        capitalise(db, account_id)
    if db.val("""SELECT EXISTS(SELECT 1 FROM lending.loans WHERE settlement_account_id=%(a)s AND status IN ('ACTIVE','RESTRUCTURED'))
          OR EXISTS(SELECT 1 FROM core.cards WHERE account_id=%(a)s AND status IN ('ORDERED','ACTIVE','FROZEN'))
          OR EXISTS(SELECT 1 FROM core.holds WHERE account_id=%(a)s AND status='ACTIVE')
          OR EXISTS(SELECT 1 FROM payments.standing_orders WHERE account_id=%(a)s AND status='ACTIVE')
          OR EXISTS(SELECT 1 FROM payments.payments WHERE debtor_account_id=%(a)s AND status IN ('PENDING_APPROVAL','HELD','SCHEDULED','ACCEPTED','SENT'))
          OR EXISTS(SELECT 1 FROM core.accounts WHERE payout_account_id=%(a)s AND status<>'CLOSED')""", {"a": account_id}):
        raise DomainError("ACCOUNT_IN_USE")
    bal = ledger.balance(db, account_id)["balance"]
    if bal > 0 and payout_account_id:
        target = db.need("SELECT id, currency, customer_id FROM core.accounts WHERE id=%s AND kind='CUSTOMER'", (payout_account_id,))
        if target["currency"] != a["currency"]:
            raise DomainError("CURRENCY_MISMATCH")
        post(db, "ACCOUNT_CLOSURE", f"Zamknięcie rachunku {a['number']}", [dr(account_id, bal, a["currency"]), cr(payout_account_id, bal, a["currency"])], f"close:{account_id}")
    elif bal:
        raise DomainError("BALANCE_NOT_ZERO", balance=bal)
    db.exec("UPDATE core.accounts SET status='CLOSED', closed_on=%s WHERE id=%s", (db.today, account_id))
    db.audit("account.closed", "account", account_id, paid_out=bal)
    return {"status": "CLOSED", "paid_out": bal}


# ── statements ──
def transactions(db: Db, account_id: int, *, date_from=None, date_to=None, q="", limit=50, offset=0) -> dict:
    cond, params = ["e.account_id=%s"], [account_id]
    for clause, v in (("e.booking_date >= %s", date_from), ("e.booking_date <= %s", date_to), ("(j.description ILIKE %s OR j.txn_id ILIKE %s OR j.reference ILIKE %s)", f"%{q}%" if q else None)):
        if v:
            cond.append(clause)
            params += [v] * clause.count("%s")
    where = " AND ".join(cond)
    return {"items": db.all(f"""SELECT e.id, j.id AS journal_id, j.txn_id, j.kind, j.description, j.reference, e.booking_date, j.value_date, j.created_at, e.side, e.amount, e.currency,
              e.fx_rate, e.amount_pln, e.balance_after, j.audit_ref, CASE WHEN j.reversal_of IS NOT NULL THEN 'REVERSAL'
              WHEN EXISTS(SELECT 1 FROM core.journals r WHERE r.reversal_of=j.id) THEN 'REVERSED' ELSE 'POSTED' END AS status
            FROM core.entries e JOIN core.journals j ON j.id=e.journal_id WHERE {where} ORDER BY e.id DESC LIMIT %s OFFSET %s""", [*params, min(limit, 1000), offset]),
            "total": db.val(f"SELECT count(*) FROM core.entries e JOIN core.journals j ON j.id=e.journal_id WHERE {where}", params)}


def make_statement(db: Db, account_id: int, start: date, end: date) -> dict:
    a = db.need("""SELECT a.*, c.display_name AS holder, c.street, c.city, c.postcode, c.number AS customer_number FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id WHERE a.id=%s""", (account_id,))
    if start > end:
        raise DomainError("VALIDATION", field="period_from")
    sign = "CASE WHEN side=%s THEN amount ELSE -amount END"
    opening = db.val(f"SELECT COALESCE(sum({sign}),0) FROM core.entries WHERE account_id=%s AND booking_date < %s", (a["normal_side"], account_id, start))
    lines = db.all("""SELECT j.txn_id, e.booking_date, j.value_date, j.kind, j.description, j.reference, e.side, e.amount, e.balance_after FROM core.entries e
        JOIN core.journals j ON j.id=e.journal_id WHERE e.account_id=%s AND e.booking_date BETWEEN %s AND %s ORDER BY e.id""", (account_id, start, end))
    debits, credits = (sum((x["amount"] for x in lines if x["side"] == s), Decimal(0)) for s in "DC")
    closing = opening + (credits - debits if a["normal_side"] == "C" else debits - credits)
    s = db.one("SELECT * FROM core.statements WHERE account_id=%s AND period_from=%s AND period_to=%s", (account_id, start, end))
    if not s and end < db.today:  # a finished period gets a permanent number
        n = db.val("SELECT COALESCE(max(number),0)+1 FROM core.statements WHERE account_id=%s", (account_id,))
        s = db.insert("core.statements", account_id=account_id, number=n, period_from=start, period_to=end, opening=opening, closing=closing, debits=debits, credits=credits)
        db.audit("statement.issued", "account", account_id, number=n)
    return {"number": s["number"] if s else None, "account": {k: a[k] for k in ("id", "number", "name", "currency", "holder", "street", "city", "postcode", "customer_number", "product_code")},
            "period_from": start, "period_to": end, "opening": opening, "closing": closing, "debits": debits, "credits": credits, "lines": lines}


def as_csv(s: dict, locale: str) -> str:
    out = io.StringIO()
    pl = locale == "pl"
    w = csv.writer(out, delimiter=";" if pl else ",")
    w.writerow(["Data księgowania", "Data waluty", "Nr transakcji", "Opis", "Kwota", "Saldo"] if pl else ["Booking date", "Value date", "Transaction ID", "Description", "Amount", "Balance"])
    for x in s["lines"]:
        amount = x["amount"] if x["side"] == "C" else -x["amount"]
        text = "'" + x["description"] if x["description"][:1] in "=+-@" else x["description"]  # no formula injection into spreadsheets
        num = [str(v).replace(".", ",") if pl else str(v) for v in (amount, x["balance_after"])]
        w.writerow([x["booking_date"].strftime("%d.%m.%Y" if pl else "%Y-%m-%d"), x["value_date"].strftime("%d.%m.%Y" if pl else "%Y-%m-%d"), x["txn_id"], text, *num])
    return "\ufeff" + out.getvalue()


def as_mt940(s: dict) -> str:
    """SWIFT MT940 customer statement, as used by corporate accounting systems."""
    ccy = s["account"]["currency"]

    def bal(tag, day, amount):
        return f":{tag}:{'C' if amount >= 0 else 'D'}{day:%y%m%d}{ccy}{str(abs(amount)).replace('.', ',')}"
    out = [":20:" + f"ST{s['period_to']:%y%m%d}{s['account']['id']}"[:16], ":25:/" + s["account"]["number"], f":28C:{s['number'] or 0:05d}/001", bal("60F", s["period_from"], s["opening"])]
    for x in s["lines"]:
        out += [f":61:{x['value_date']:%y%m%d}{x['booking_date']:%m%d}{x['side']}{str(x['amount']).replace('.', ',')}NTRF{x['txn_id'][-16:]}", ":86:" + x["description"][:65]]
    return "\r\n".join(out + [bal("62F", s["period_to"], s["closing"]), "-"])


# ── cards ──
def order_card(db: Db, account_id: int, customer_id: int, kind: str = "DEBIT") -> dict:
    a = own_account(db, account_id, customer_id)
    require_verified(db, customer_id)
    c = db.need("SELECT kind, display_name FROM crm.customers WHERE id=%s", (customer_id,))
    if a["status"] != "ACTIVE" or a["matures_on"] or (kind == "CREDIT") != (a["kind"] == "LOAN"):
        raise DomainError("PRODUCT_NOT_AVAILABLE")
    card = db.insert("core.cards", account_id=account_id, customer_id=customer_id, kind=kind, token=f"tok_{secrets.token_hex(12)}", last4=f"{secrets.randbelow(10000):04d}",
                     embossed_name=c["display_name"].upper()[:26], expires_on=add_months(db.today.replace(day=1), 48) - timedelta(1))
    db.audit("card.ordered", "card", card["id"], kind=kind)
    return card


CARD_MOVES = {"activate": (["ORDERED"], "ACTIVE"), "freeze": (["ACTIVE"], "FROZEN"), "unfreeze": (["FROZEN"], "ACTIVE"), "block": (["ORDERED", "ACTIVE", "FROZEN"], "BLOCKED")}


def move_card(db: Db, card_id: int, action: str) -> dict:
    if action not in CARD_MOVES:
        raise DomainError("VALIDATION", field="action")
    allowed, to = CARD_MOVES[action]
    card = db.one("UPDATE core.cards SET status=%s WHERE id=%s AND status = ANY(%s) RETURNING *", (to, card_id, allowed))
    if not card:
        raise DomainError("INVALID_STATE", status=db.need("SELECT status FROM core.cards WHERE id=%s", (card_id,))["status"])
    db.audit("card." + action, "card", card_id)
    return card


def authorise_card(db: Db, card_id: int, merchant: str, mcc: str, amount: Decimal, channel: str, key: str) -> dict:
    """Card scheme authorisation (sandbox adapter). Declines are recorded, not raised."""
    card = db.need("SELECT c.*, a.currency FROM core.cards c JOIN core.accounts a ON a.id=c.account_id WHERE c.id=%s FOR UPDATE OF c", (card_id,))
    code = None
    spent = db.val("SELECT COALESCE(sum(amount),0) FROM core.card_transactions WHERE card_id=%s AND booked_on=%s AND status='APPROVED'", (card_id, db.today))
    if card["status"] != "ACTIVE" or card["expires_on"] < db.today:
        code = "CARD_NOT_ACTIVE"
    elif (channel == "ONLINE" and not card["online_enabled"]) or (channel == "CONTACTLESS" and not card["contactless_enabled"]):
        code = "CHANNEL_DISABLED"
    elif spent + amount > card["daily_limit"]:
        code = "DAILY_LIMIT"
    journal = None
    if not code:
        try:
            with db.conn.transaction():  # savepoint: a declined authorisation must not abort the caller
                journal = post(db, "CARD", f"Karta *{card['last4']} {merchant}", [dr(card["account_id"], amount, card["currency"]), cr(gl(db, "2210", card["currency"]), amount, card["currency"])], key)
        except Exception as exc:
            from ...shared.errors import from_database
            err = from_database(exc)
            if err is None or err.code not in ("INSUFFICIENT_FUNDS", "CREDIT_LIMIT_EXCEEDED", "ACCOUNT_BLOCKED"):
                raise
            code = err.code
    return db.insert("core.card_transactions", card_id=card_id, merchant=merchant, mcc=mcc, amount=amount, currency=card["currency"], channel=channel,
                     status="DECLINED" if code else "APPROVED", decline_code=code, journal_id=journal["id"] if journal else None, booked_on=db.today)


def settle_cards(db: Db) -> dict:
    """Settle the previous day's card clearing with the card scheme through the NBP account."""
    rows = db.all("""SELECT currency, sum(amount) AS total FROM core.card_transactions WHERE status='APPROVED' AND booked_on=%s GROUP BY 1""", (db.today,))
    for r in rows:
        nostro = "1020" if r["currency"] == "PLN" else "1110"
        post(db, "CARD_SETTLEMENT", f"Rozliczenie kart {db.today}", [dr(gl(db, "2210", r["currency"]), r["total"], r["currency"]), cr(gl(db, nostro, r["currency"]), r["total"], r["currency"])], f"cards:{r['currency']}:{db.today}")
    return {"currencies": len(rows)}


def request_credit_card(db: Db, customer_id: int, limit: Decimal) -> dict:
    require_verified(db, customer_id)
    c = db.need("SELECT id, kind, display_name FROM crm.customers WHERE id=%s", (customer_id,))
    if c["kind"] != "INDIVIDUAL":
        raise DomainError("PRODUCT_NOT_AVAILABLE")
    if not 500 <= limit <= 50000:
        raise DomainError("PRODUCT_LIMIT")
    return approvals.request(db, "accounts.credit_card", "customer", customer_id, f"{c['display_name']} · limit {limit} PLN", "lending.approve", amount_pln=limit, payload={"limit": str(limit)})


@approvals.operation("accounts.credit_card")
def _open_credit_card(db: Db, req: dict):
    c = db.need("SELECT id, branch_id FROM crm.customers WHERE id=%s", (int(req["entity_id"]),))
    p = db.need("SELECT * FROM core.products WHERE code='KARTA_KREDYTOWA'")
    a = new_account(db, c, p, "PLN", credit_limit=Decimal(req["payload"]["limit"]))
    order_card(db, a["id"], c["id"], "CREDIT")
    db.audit("credit_card.opened", "account", a["id"], limit=req["payload"]["limit"])


def accrue_credit_cards(db: Db, until: date) -> dict:
    """Card interest is charged monthly to the card account; the daily accrual goes to income."""
    rows = db.all("""WITH ins AS (INSERT INTO core.interest_accruals(account_id, accrual_date, balance, annual_rate, amount)
          SELECT a.id, d::date, b.balance, p.interest_rate, b.balance * p.interest_rate / 365 FROM core.accounts a JOIN core.products p ON p.code=a.product_code
          JOIN core.account_balances b ON b.account_id=a.id CROSS JOIN generate_series(%s::date, %s::date - 1, interval '1 day') d WHERE p.family='CREDIT_CARD' AND a.status='ACTIVE' AND b.balance > 0 ON CONFLICT DO NOTHING RETURNING amount)
        SELECT count(*) AS n, COALESCE(sum(amount),0) AS total FROM ins""", (db.today, until))
    ledger.accrue(db, "cards", "1410", "4010", "PLN", rows[0]["total"], f"Odsetki od kart kredytowych {db.today}", f"accr:card:{db.today}")
    return {"accounts": rows[0]["n"]}


def charge_card_interest(db: Db) -> dict:
    rows = db.all("""SELECT i.account_id, sum(i.amount) AS total FROM core.interest_accruals i JOIN core.accounts a ON a.id=i.account_id
        WHERE a.kind='LOAN' AND i.capitalised_by IS NULL GROUP BY 1 ORDER BY 1""")
    for r in rows:
        amount = rnd(r["total"])
        if amount > 0:
            j = post(db, "INTEREST", "Odsetki od karty kredytowej", [dr(r["account_id"], amount, "PLN"), cr(gl(db, "1410", "PLN"), amount, "PLN")], f"cardint:{r['account_id']}:{db.today}", force=True)
            db.exec("UPDATE core.interest_accruals SET capitalised_by=%s WHERE account_id=%s AND capitalised_by IS NULL", (j["id"], r["account_id"]))
    return {"accounts": len(rows)}

"""Primary financial statements, derived only from ledger entries."""
from decimal import Decimal

from ...shared.db import Db

D = Decimal
ASSET_LINES = ["CASH_NBP", "DUE_FROM_BANKS", "LOANS", "SECURITIES", "FIXED_ASSETS", "OTHER_ASSETS"]
LIABILITY_LINES = ["CUSTOMER_DEPOSITS", "DUE_TO_BANKS", "BONDS_ISSUED", "OTHER_LIABILITIES"]
EQUITY_LINES = ["SHARE_CAPITAL", "RESERVES", "RETAINED_EARNINGS"]


def gl_balances(db: Db, on=None) -> list[dict]:
    """Balance per GL account and currency in the account's normal side: live for today, end-of-day snapshot for earlier dates."""
    if on is None or on >= db.today:
        return db.all("""SELECT g.code, g.name_en, g.name_pl, g.type, g.normal_side, g.line, a.currency, sum(b.debit_total) AS debits, sum(b.credit_total) AS credits,
              sum(CASE g.normal_side WHEN 'D' THEN b.debit_total-b.credit_total ELSE b.credit_total-b.debit_total END) AS balance,
              sum(CASE g.normal_side WHEN 'D' THEN b.debit_total-b.credit_total ELSE b.credit_total-b.debit_total END) * fx.mid(a.currency, core.business_date()) AS balance_pln
            FROM core.balances b JOIN core.accounts a ON a.id=b.account_id JOIN core.gl_accounts g ON g.code=a.gl_code GROUP BY g.code, a.currency ORDER BY g.code, a.currency""")
    return db.all("""SELECT g.code, g.name_en, g.name_pl, g.type, g.normal_side, g.line, d.currency, d.balance, d.balance_pln FROM accounting.daily_balances d JOIN core.gl_accounts g ON g.code=d.gl_code
        WHERE d.snapshot_date=(SELECT max(snapshot_date) FROM accounting.daily_balances WHERE snapshot_date <= %s) ORDER BY g.code, d.currency""", (on,))


def trial_balance(db: Db, on=None) -> dict:
    rows, totals = gl_balances(db, on), {}
    for r in rows:
        d = r["balance"] if r["normal_side"] == "D" else -r["balance"]
        r["debit_balance"], r["credit_balance"] = max(d, D(0)), max(-d, D(0))
        t = totals.setdefault(r["currency"], {"currency": r["currency"], "debit": D(0), "credit": D(0)})
        t["debit"] += r["debit_balance"]
        t["credit"] += r["credit_balance"]
    return {"rows": rows, "totals": list(totals.values()), "balanced": all(t["debit"] == t["credit"] for t in totals.values())}


def balance_sheet(db: Db, on=None) -> dict:
    rows = gl_balances(db, on)
    lines: dict[str, Decimal] = {}
    raw = {"ASSET": D(0), "LIABILITY": D(0), "EQUITY": D(0)}
    detail: dict[str, dict] = {}
    result = D(0)
    for r in rows:
        v = D(r["balance_pln"])
        if r["type"] == "ASSET":
            v = v if r["normal_side"] == "D" else -v
        elif r["type"] in ("INCOME", "EXPENSE"):
            result += v if r["type"] == "INCOME" else -v
            continue
        elif r["type"] == "OFF_BALANCE":
            continue
        raw[r["type"]] += v
        lines[r["line"]] = lines.get(r["line"], D(0)) + v
        d = detail.setdefault(r["code"], {"code": r["code"], "name_en": r["name_en"], "name_pl": r["name_pl"], "line": r["line"], "amount": D(0)})
        d["amount"] += v

    def block(names):
        return [{"line": n, "amount": round(lines.get(n, D(0)), 2), "accounts": [{**x, "amount": round(x["amount"], 2)} for x in detail.values() if x["line"] == n and x["amount"]]} for n in names]
    assets, liabilities, equity = block(ASSET_LINES), block(LIABILITY_LINES), block(EQUITY_LINES) + [{"line": "CURRENT_RESULT", "amount": round(result, 2), "accounts": []}]
    total = {"total_assets": round(raw["ASSET"], 2), "total_liabilities": round(raw["LIABILITY"], 2), "total_equity": round(raw["EQUITY"] + result, 2)}
    return {"on": on or db.today, "assets": assets, "liabilities": liabilities, "equity": equity, **total,
            "difference": round(raw["ASSET"] - raw["LIABILITY"] - raw["EQUITY"] - result, 2),
            "off_balance": [{"code": r["code"], "name_en": r["name_en"], "name_pl": r["name_pl"], "currency": r["currency"], "amount": r["balance"]} for r in rows if r["type"] == "OFF_BALANCE" and r["normal_side"] == "D" and r["balance"]]}


def income_statement(db: Db, start, end) -> dict:
    rows = db.all("""SELECT g.code, g.name_en, g.name_pl, g.type, g.line, sum(CASE WHEN e.side=g.normal_side THEN e.amount_pln ELSE -e.amount_pln END) AS amount
        FROM core.entries e JOIN core.journals j ON j.id=e.journal_id JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code
        WHERE a.kind='INTERNAL' AND g.type IN ('INCOME','EXPENSE') AND e.booking_date BETWEEN %s AND %s AND j.kind<>'YEAR_END_CLOSE' GROUP BY 1,2,3,4,5 ORDER BY 1""", (start, end))
    v = {}
    for r in rows:
        v[r["line"]] = v.get(r["line"], D(0)) + r["amount"]

    def g(k):
        return v.get(k, D(0))
    nii, fees = g("INTEREST_INCOME") - g("INTEREST_EXPENSE"), g("FEE_INCOME") - g("FEE_EXPENSE")
    income = nii + fees + g("TRADING_RESULT") + g("OTHER_INCOME")
    opex = g("STAFF_COSTS") + g("ADMIN_COSTS") + g("DEPRECIATION") + g("LEVIES") + g("OTHER_EXPENSES")
    pretax = income - opex - g("IMPAIRMENT")
    return {"from": start, "to": end, "interest_income": g("INTEREST_INCOME"), "interest_expense": g("INTEREST_EXPENSE"), "net_interest_income": nii, "fee_income": g("FEE_INCOME"), "fee_expense": g("FEE_EXPENSE"),
            "net_fee_income": fees, "trading_result": g("TRADING_RESULT"), "other_income": g("OTHER_INCOME"), "operating_income": income, "staff_costs": g("STAFF_COSTS"), "admin_costs": g("ADMIN_COSTS"),
            "depreciation": g("DEPRECIATION"), "levies": g("LEVIES"), "other_expenses": g("OTHER_EXPENSES"), "operating_expenses": opex, "impairment": g("IMPAIRMENT"), "profit_before_tax": pretax,
            "income_tax": g("INCOME_TAX"), "net_profit": pretax - g("INCOME_TAX"), "accounts": rows}


def cash_flow(db: Db, start, end) -> dict:
    """Direct method: every journal that touches cash is explained by its other side."""
    rows = db.all("""WITH j AS (SELECT DISTINCT e.journal_id FROM core.entries e JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code
              WHERE g.cash_flow='CASH' AND e.booking_date BETWEEN %s AND %s)
        SELECT g.cash_flow AS activity, g.line, sum(CASE e.side WHEN 'C' THEN e.amount_pln ELSE -e.amount_pln END) AS amount
        FROM core.entries e JOIN j USING (journal_id) JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code
        WHERE g.cash_flow<>'CASH' AND g.type<>'OFF_BALANCE' GROUP BY 1,2 ORDER BY 1,2""", (start, end))
    cash = "SELECT COALESCE(sum(balance_pln),0) FROM accounting.daily_balances WHERE gl_code IN ('1010','1020','1110') AND snapshot_date=(SELECT max(snapshot_date) FROM accounting.daily_balances WHERE snapshot_date {} %s)"
    opening = db.val(cash.format("<"), (start,))
    closing = db.val(cash.format("<="), (end,)) if end < db.today else round(sum((r["balance_pln"] for r in gl_balances(db) if r["code"] in ("1010", "1020", "1110")), D(0)), 2)
    totals = {k: sum((r["amount"] for r in rows if r["activity"] == a), D(0)) for k, a in (("operating", "OPERATING"), ("investing", "INVESTING"), ("financing", "FINANCING"), ("other", "NONE"))}
    return {"from": start, "to": end, "rows": rows, **totals, "opening_cash": opening, "closing_cash": closing, "fx_effect": closing - opening - sum(totals.values())}


def snapshot(db: Db):
    db.exec("DELETE FROM accounting.daily_balances WHERE snapshot_date=%s", (db.today,))
    db.many("INSERT INTO accounting.daily_balances(snapshot_date, gl_code, currency, balance, balance_pln) VALUES (%s,%s,%s,%s,%s)",
            [(db.today, r["code"], r["currency"], r["balance"], r["balance_pln"]) for r in gl_balances(db) if r["balance"]])

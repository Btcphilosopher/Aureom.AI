"""Regulatory reporting interfaces.

Each report has a builder that takes figures from the ledger and the risk engine, and validation rules. The output is the bank's
internal data point set; the mapping to the authority's taxonomy (XBRL-CSV for EBA DPM, SIS files for NBP, XML for GIIF) is a
versioned adapter that has to be certified for the production deployment.
"""
from decimal import Decimal

from ...shared.db import Db
from ..accounting import statements
from ..risk import engine

REPORTS = {
    "FINREP_BS": ("KNF", "FINREP F 01 Balance sheet", "FINREP F 01 Bilans", "QUARTERLY"),
    "FINREP_PL": ("KNF", "FINREP F 02 Profit and loss", "FINREP F 02 Rachunek zysków i strat", "QUARTERLY"),
    "COREP_OF": ("KNF", "COREP C 01–C 03 Own funds and requirements", "COREP C 01–C 03 Fundusze własne i wymogi", "QUARTERLY"),
    "COREP_LCR": ("EBA", "COREP C 72–C 76 Liquidity coverage", "COREP C 72–C 76 Pokrycie płynności", "MONTHLY"),
    "COREP_LE": ("EBA", "COREP C 26–C 31 Large exposures", "COREP C 26–C 31 Duże ekspozycje", "QUARTERLY"),
    "FINREP_NPE": ("EBA", "FINREP F 18 Non-performing exposures", "FINREP F 18 Ekspozycje nieobsługiwane", "QUARTERLY"),
    "NBP_BSI": ("NBP", "Monetary statistics (deposits and loans)", "Statystyka monetarna (depozyty i kredyty)", "MONTHLY"),
    "NBP_PAYMENTS": ("NBP", "Payment statistics", "Statystyka płatności", "QUARTERLY"),
    "NBP_RESERVE": ("NBP", "Required reserve calculation", "Wyliczenie rezerwy obowiązkowej", "MONTHLY"),
    "GIIF_THRESHOLD": ("GIIF", "Transactions above EUR 15,000", "Transakcje powyżej 15 000 EUR", "MONTHLY"),
    "BFG_GUARANTEE": ("BFG", "Covered deposits", "Środki gwarantowane", "QUARTERLY"),
    "PSD2_FRAUD": ("EBA", "Payment fraud statistics (PSD2 Art. 96(6))", "Statystyka oszustw płatniczych (PSD2 art. 96 ust. 6)", "SEMI_ANNUAL"),
}
RESERVE_RATE = Decimal("0.035")


def build(db: Db, code: str, start, end) -> tuple[dict, list[dict]]:
    checks: list[dict] = []

    def check(rule: str, ok: bool, **d):
        checks.append({"rule": rule, "passed": bool(ok), **d})

    if code == "FINREP_BS":
        b = statements.balance_sheet(db, end)
        check("assets_equal_liabilities_and_equity", abs(b["difference"]) < Decimal("1"), difference=b["difference"])
        check("cash_not_negative", all(x["amount"] >= 0 for x in b["assets"] if x["line"] == "CASH_NBP"))
        return b, checks
    if code == "FINREP_PL":
        p = statements.income_statement(db, start, end)
        check("net_profit_reconciles", p["net_profit"] == p["operating_income"] - p["operating_expenses"] - p["impairment"] - p["income_tax"])
        return p, checks
    if code == "COREP_OF":
        c = engine.capital(db)
        check("total_capital_ratio_above_8pct", c["total_capital_ratio"] >= 0.08, ratio=c["total_capital_ratio"])
        check("rwa_positive", c["rwa_total"] > 0)
        return c, checks
    if code == "COREP_LCR":
        q = engine.liquidity(db)
        check("lcr_above_100pct", q["lcr"] >= 1, ratio=q["lcr"])
        return q, checks
    if code == "COREP_LE":
        c = engine.concentration(db)
        check("no_exposure_above_25pct_of_own_funds", c["largest_ratio"] <= 0.25, ratio=c["largest_ratio"])
        return c, checks
    if code == "FINREP_NPE":
        r = db.all("""SELECT p.segment, l.stage, count(*) AS loans, sum(b.balance * fx.mid(l.currency, %s)) AS gross, COALESCE(sum(pv.ecl_pln), 0) AS allowance
            FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id
            LEFT JOIN lending.provisions pv ON pv.loan_id=l.id AND pv.run_date=(SELECT max(run_date) FROM lending.provisions)
            WHERE l.status IN ('ACTIVE','RESTRUCTURED') GROUP BY 1,2 ORDER BY 1,2""", (end,))
        check("allowance_not_above_gross", all(x["allowance"] <= x["gross"] for x in r))
        return {"rows": r}, checks
    if code == "NBP_BSI":
        r = db.all("""SELECT a.gl_code, g.name_en, g.name_pl, a.currency, c.kind AS sector, count(*) AS accounts, sum(b.balance) AS balance,
              sum(b.balance * fx.mid(a.currency, %s)) AS balance_pln FROM core.accounts a JOIN core.gl_accounts g ON g.code=a.gl_code
            JOIN core.account_balances b ON b.account_id=a.id JOIN crm.customers c ON c.id=a.customer_id WHERE a.status<>'CLOSED' GROUP BY 1,2,3,4,5 ORDER BY 1,4,5""", (end,))
        check("has_rows", bool(r))
        return {"rows": r}, checks
    if code == "NBP_PAYMENTS":
        r = db.all("""SELECT rail, direction, status, count(*) AS payments, sum(amount * fx.mid(currency, booked_on)) AS value_pln FROM payments.payments
            WHERE booked_on BETWEEN %s AND %s GROUP BY 1,2,3 ORDER BY 1,2,3""", (start, end))
        return {"rows": r}, checks
    if code == "NBP_RESERVE":
        base = db.val("""SELECT COALESCE(avg(t), 0) FROM (SELECT snapshot_date, sum(balance_pln) AS t FROM accounting.daily_balances
            WHERE gl_code IN ('2010','2020','2030','2040','2050') AND snapshot_date BETWEEN %s AND %s GROUP BY 1) x""", (start, end))
        held = db.val("SELECT COALESCE(avg(balance_pln), 0) FROM accounting.daily_balances WHERE gl_code='1020' AND snapshot_date BETWEEN %s AND %s", (start, end))
        required = max(Decimal(0), round(base * RESERVE_RATE - 2_152_000, 2))  # EUR 500k allowance, simplified to a PLN amount
        check("average_balance_covers_requirement", held >= required, required=required, held=round(held, 2))
        return {"average_deposits": round(base, 2), "rate": RESERVE_RATE, "required_reserve": required, "average_held": round(held, 2)}, checks
    if code == "GIIF_THRESHOLD":
        r = db.all("""SELECT p.reference, p.direction, p.rail, p.booked_on, p.amount, p.currency, p.debtor_name, p.creditor_name, p.creditor_country, p.title
            FROM payments.payments p WHERE p.booked_on BETWEEN %s AND %s AND p.status IN ('SETTLED','SENT','ACCEPTED') AND p.direction<>'INTERNAL'
              AND p.amount * fx.mid(p.currency, p.booked_on) >= 15000 * fx.mid('EUR', p.booked_on) ORDER BY p.id LIMIT 5000""", (start, end))
        check("parties_identified", all(x["debtor_name"] and x["creditor_name"] for x in r))
        return {"count": len(r), "rows": r}, checks
    if code == "BFG_GUARANTEE":
        limit = 100000 * db.val("SELECT fx.mid('EUR', %s)", (end,))
        r = db.one("""SELECT count(*) AS depositors, COALESCE(sum(t),0) AS deposits, COALESCE(sum(LEAST(t, %s)),0) AS covered FROM
            (SELECT a.customer_id, sum(b.balance * fx.mid(a.currency, %s)) AS t FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id
             WHERE a.kind='CUSTOMER' GROUP BY 1 HAVING sum(b.balance) > 0) x""", (limit, end))
        check("covered_not_above_deposits", r["covered"] <= r["deposits"])
        return {**r, "limit_pln": round(limit, 2)}, checks
    if code == "PSD2_FRAUD":
        r = db.one("""SELECT count(*) AS payments, COALESCE(sum(amount * fx.mid(currency, booked_on)),0) AS value_pln FROM payments.payments WHERE direction<>'IN' AND booked_on BETWEEN %s AND %s""", (start, end))
        f = db.one("SELECT count(*) AS cases, COALESCE(sum(gross_loss),0) AS loss FROM risk.operational_events WHERE category='EXTERNAL_FRAUD' AND occurred_on BETWEEN %s AND %s", (start, end))
        return {**r, "fraud_cases": f["cases"], "fraud_loss_pln": f["loss"]}, checks
    raise KeyError(code)

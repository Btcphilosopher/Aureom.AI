"""Management reporting: board view, seven role views and the automated report archive.

Views are data, not layout: {kpis, charts, tables} with stable keys. The front end translates the keys and draws them.
"""
from datetime import timedelta
from decimal import Decimal

from ...shared.calendar import add_months, month_end
from ...shared.db import Db
from ...shared.errors import DomainError
from ..accounting import statements
from ..risk import engine

D = Decimal
ROLE_VIEWS = {"CEO": "CEO", "CFO": "CFO", "CRO": "CRO", "HEAD_TREASURY": "TREASURY", "HEAD_RETAIL": "RETAIL", "HEAD_CORPORATE": "CORPORATE", "HEAD_COMPLIANCE": "COMPLIANCE"}
VIEWS = ["CEO", "CFO", "CRO", "TREASURY", "RETAIL", "CORPORATE", "COMPLIANCE"]


def kpi(key: str, value, unit: str = "PLN", previous=None, good: str | None = None) -> dict:
    return {"key": key, "value": value, "unit": unit, "previous": previous, "good": good}


def chart(key: str, kind: str, x: str, series: list[str], data: list[dict], unit: str = "PLN") -> dict:
    return {"key": key, "type": kind, "x": x, "series": series, "unit": unit, "data": data}


def table(key: str, columns: list[tuple[str, str]], rows: list[dict]) -> dict:
    return {"key": key, "columns": [{"key": k, "unit": u} for k, u in columns], "rows": rows}


def history(db: Db, days: int = 180) -> list[dict]:
    """Balance-sheet history from the end-of-day snapshots."""
    return db.all("""SELECT d.snapshot_date AS date,
          round(sum(CASE WHEN g.type='ASSET' THEN CASE g.normal_side WHEN 'D' THEN d.balance_pln ELSE -d.balance_pln END ELSE 0 END),2) AS total_assets,
          round(sum(CASE WHEN g.line='CUSTOMER_DEPOSITS' THEN d.balance_pln ELSE 0 END),2) AS customer_deposits,
          round(sum(CASE WHEN g.line='LOANS' THEN CASE g.normal_side WHEN 'D' THEN d.balance_pln ELSE -d.balance_pln END ELSE 0 END),2) AS loan_portfolio,
          round(sum(CASE WHEN g.type='EQUITY' OR g.type='INCOME' THEN d.balance_pln WHEN g.type='EXPENSE' THEN -d.balance_pln ELSE 0 END),2) AS equity
        FROM accounting.daily_balances d JOIN core.gl_accounts g ON g.code=d.gl_code WHERE d.snapshot_date > core.business_date() - %s::int GROUP BY 1 ORDER BY 1""", (days,))


def monthly_results(db: Db, months: int = 12) -> list[dict]:
    rows = db.all("""SELECT to_char(e.booking_date,'YYYY-MM') AS month, g.line, sum(CASE WHEN g.type='INCOME' THEN 1 ELSE -1 END * CASE WHEN e.side=g.normal_side THEN e.amount_pln ELSE -e.amount_pln END) AS v
        FROM core.entries e JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code JOIN core.journals j ON j.id=e.journal_id
        WHERE a.kind='INTERNAL' AND g.type IN ('INCOME','EXPENSE') AND j.kind<>'YEAR_END_CLOSE' AND e.booking_date >= %s GROUP BY 1,2""", (add_months(db.today.replace(day=1), 1 - months),))
    out: dict[str, dict] = {}
    for r in rows:
        m = out.setdefault(r["month"], {"month": r["month"], "net_interest_income": D(0), "net_fee_income": D(0), "trading_and_other": D(0), "operating_expenses": D(0), "impairment": D(0), "net_profit": D(0)})
        key = {"INTEREST_INCOME": "net_interest_income", "INTEREST_EXPENSE": "net_interest_income", "FEE_INCOME": "net_fee_income", "FEE_EXPENSE": "net_fee_income", "TRADING_RESULT": "trading_and_other", "OTHER_INCOME": "trading_and_other",
               "IMPAIRMENT": "impairment"}.get(r["line"], "operating_expenses" if r["line"] != "INCOME_TAX" else None)
        if key:
            m[key] += -r["v"] if key in ("operating_expenses", "impairment") else r["v"]
        m["net_profit"] += r["v"]
    return [out[k] for k in sorted(out)]


def volumes(db: Db, days: int = 60) -> list[dict]:
    return db.all("""SELECT booked_on AS date, count(*) AS transactions, round(sum(amount*fx.mid(currency, booked_on)),2) AS volume_pln FROM payments.payments
        WHERE booked_on > core.business_date() - %s::int AND status IN ('ACCEPTED','SENT','SETTLED') GROUP BY 1 ORDER BY 1""", (days,))


def base_figures(db: Db) -> dict:
    """Headline figures with a comparison to roughly a month earlier."""
    today, before = db.today, db.val("SELECT max(snapshot_date) FROM accounting.daily_balances WHERE snapshot_date <= core.business_date() - 30")
    b = statements.balance_sheet(db)
    p = statements.balance_sheet(db, before) if before else None
    ytd = statements.income_statement(db, today.replace(month=1, day=1), today)
    last_start = add_months(today.replace(day=1), -1)
    last, prior = statements.income_statement(db, last_start, month_end(last_start)), statements.income_statement(db, add_months(last_start, -1), last_start - timedelta(1))

    def line(sheet, block, name):
        return next((x["amount"] for x in sheet[block] if x["line"] == name), D(0)) if sheet else None
    vol = db.one("""SELECT count(*) AS n, COALESCE(sum(amount*fx.mid(currency, booked_on)),0) AS v FROM payments.payments WHERE booked_on=(SELECT max(booked_on) FROM payments.payments WHERE booked_on < core.business_date()) AND status IN ('ACCEPTED','SENT','SETTLED')""")
    return {"b": b, "p": p, "ytd": ytd, "last": last, "prior": prior, "line": line, "volume": vol, "compared_to": before, "last_month": last_start,
            "capital": engine.capital(db), "liquidity": engine.liquidity(db), "npl": engine.expected_credit_loss(db)}


def executive(db: Db) -> dict:
    f = base_figures(db)
    b, p, line = f["b"], f["p"], f["line"]
    kpis = [
        kpi("total_assets", b["total_assets"], previous=p and p["total_assets"], good="up"), kpi("total_liabilities", b["total_liabilities"], previous=p and p["total_liabilities"]),
        kpi("customer_deposits", line(b, "liabilities", "CUSTOMER_DEPOSITS"), previous=line(p, "liabilities", "CUSTOMER_DEPOSITS"), good="up"),
        kpi("loan_portfolio", line(b, "assets", "LOANS"), previous=line(p, "assets", "LOANS"), good="up"), kpi("equity", b["total_equity"], previous=p and p["total_equity"], good="up"),
        kpi("net_interest_income", f["last"]["net_interest_income"], previous=f["prior"]["net_interest_income"], good="up"), kpi("operating_income", f["last"]["operating_income"], previous=f["prior"]["operating_income"], good="up"),
        kpi("operating_expenses", f["last"]["operating_expenses"], previous=f["prior"]["operating_expenses"], good="down"), kpi("net_profit", f["last"]["net_profit"], previous=f["prior"]["net_profit"], good="up"),
        kpi("liquidity_ratio", f["liquidity"]["lcr"], "RATIO"), kpi("capital_ratio", f["capital"]["total_capital_ratio"], "RATIO"), kpi("npl_ratio", f["npl"]["npl_ratio"], "RATIO", good="down"),
        kpi("daily_volume", round(f["volume"]["v"], 2)), kpi("daily_transactions", f["volume"]["n"], "COUNT")]
    h, m = history(db), monthly_results(db)
    return {"business_date": db.today, "compared_to": f["compared_to"], "result_month": f["last_month"], "kpis": kpis,
            "charts": [chart("balance_history", "line", "date", ["total_assets", "customer_deposits", "loan_portfolio"], h), chart("equity_history", "line", "date", ["equity"], h),
                       chart("monthly_income", "stacked", "month", ["net_interest_income", "net_fee_income", "trading_and_other"], m), chart("monthly_profit", "bar", "month", ["net_profit"], m), chart("daily_volumes", "bar", "date", ["volume_pln"], volumes(db))],
            "tables": [table("comparison", [("line", "KEY"), ("current", "PLN"), ("previous", "PLN"), ("change", "PLN")],
                             [{"line": x["line"], "current": x["amount"], "previous": q["amount"], "change": x["amount"] - q["amount"]} for block in ("assets", "liabilities", "equity") for x, q in zip(b[block], p[block], strict=True)] if p else [])]}


# ── views of the individual executives ──
def view(db: Db, name: str) -> dict:
    if name not in VIEWS:
        raise DomainError("NOT_FOUND")
    return {"view": name, "business_date": db.today, **globals()[f"_{name.lower()}"](db)}


def _ceo(db: Db) -> dict:
    f = base_figures(db)
    ytd, b = f["ytd"], f["b"]
    months = max(db.today.month, 1)
    lims = engine.limits(db)
    cost_income = ytd["operating_expenses"] / ytd["operating_income"] if ytd["operating_income"] else D(0)
    clients = db.one("SELECT count(*) FILTER (WHERE status='ACTIVE') AS n, count(*) FILTER (WHERE kind='COMPANY' AND status='ACTIVE') AS companies FROM crm.customers")
    branches = db.all("""SELECT b.name, b.city, COALESCE(sum(ab.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.kind='CUSTOMER'),0) AS deposits, COALESCE(sum(ab.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.kind='LOAN'),0) AS loans
        FROM org.branches b LEFT JOIN core.accounts a ON a.branch_id=b.id AND a.kind<>'INTERNAL' LEFT JOIN core.account_balances ab ON ab.account_id=a.id GROUP BY b.id ORDER BY deposits DESC LIMIT 10""")
    return {"kpis": [kpi("net_profit_ytd", ytd["net_profit"]), kpi("return_on_equity", round(ytd["net_profit"] / months * 12 / b["total_equity"], 4) if b["total_equity"] else 0, "RATIO"), kpi("cost_income", round(cost_income, 4), "RATIO", good="down"),
                     kpi("total_assets", b["total_assets"], previous=f["p"] and f["p"]["total_assets"], good="up"), kpi("capital_ratio", f["capital"]["total_capital_ratio"], "RATIO"), kpi("customers", clients["n"], "COUNT"),
                     kpi("limits_breached", sum(x["status"] == "BREACH" for x in lims), "COUNT", good="down"), kpi("approvals_waiting", db.val("SELECT count(*) FROM iam.approval_requests WHERE status='PENDING' AND scope='BANK'"), "COUNT")],
            "charts": [chart("monthly_profit", "bar", "month", ["net_profit"], monthly_results(db)), chart("balance_history", "line", "date", ["customer_deposits", "loan_portfolio"], history(db))],
            "tables": [table("limits", [("name", "TEXT"), ("value", "LIMIT"), ("hard_limit", "LIMIT"), ("status", "STATUS")], [{**{k: x[k] for k in ("name_en", "name_pl", "value", "hard_limit", "status", "unit")}} for x in lims]),
                       table("top_branches", [("name", "TEXT"), ("city", "TEXT"), ("deposits", "PLN"), ("loans", "PLN")], branches)]}


def _cfo(db: Db) -> dict:
    f = base_figures(db)
    ytd = f["ytd"]
    lines = ["net_interest_income", "net_fee_income", "trading_result", "other_income", "operating_income", "staff_costs", "admin_costs", "depreciation", "levies", "other_expenses", "impairment", "profit_before_tax", "income_tax", "net_profit"]
    earning = sum((x["amount"] for x in f["b"]["assets"] if x["line"] in ("LOANS", "SECURITIES", "DUE_FROM_BANKS")), D(0))
    m = monthly_results(db)
    return {"kpis": [kpi("net_interest_income", f["last"]["net_interest_income"], previous=f["prior"]["net_interest_income"], good="up"), kpi("net_interest_margin", round(f["last"]["net_interest_income"] * 12 / earning, 4) if earning else 0, "RATIO"),
                     kpi("operating_expenses", f["last"]["operating_expenses"], previous=f["prior"]["operating_expenses"], good="down"), kpi("net_profit", f["last"]["net_profit"], previous=f["prior"]["net_profit"], good="up"), kpi("net_profit_ytd", ytd["net_profit"]),
                     kpi("own_funds", f["capital"]["own_funds"]), kpi("open_periods", db.val("SELECT count(*) FROM accounting.periods WHERE status='OPEN' AND ends_on < core.business_date()"), "COUNT", good="down"),
                     kpi("payables_overdue", db.val("SELECT COALESCE(sum(gross),0) FROM accounting.invoices WHERE kind='PAYABLE' AND status='POSTED' AND due_on < core.business_date()"), good="down")],
            "charts": [chart("monthly_income", "stacked", "month", ["net_interest_income", "net_fee_income", "trading_and_other"], m), chart("monthly_costs", "stacked", "month", ["operating_expenses", "impairment"], m)],
            "tables": [table("income_statement", [("line", "KEY"), ("last_month", "PLN"), ("prior_month", "PLN"), ("ytd", "PLN")], [{"line": k, "last_month": f["last"][k], "prior_month": f["prior"][k], "ytd": ytd[k]} for k in lines])]}


def _cro(db: Db) -> dict:
    c, q, e, con, var = engine.capital(db), engine.liquidity(db), engine.expected_credit_loss(db), engine.concentration(db), engine.value_at_risk(db)
    trend = db.all("""SELECT run_date AS date, sum(ecl_pln) AS allowance, sum(ead) FILTER (WHERE stage=3) AS stage3 FROM lending.provisions GROUP BY 1 ORDER BY 1""")
    return {"kpis": [kpi("capital_ratio", c["total_capital_ratio"], "RATIO"), kpi("lcr", q["lcr"], "RATIO"), kpi("nsfr", q["nsfr"], "RATIO"), kpi("npl_ratio", e["npl_ratio"], "RATIO", good="down"), kpi("ecl", e["ecl"], good="down"),
                     kpi("var_10d", var["var_10d"], good="down"), kpi("largest_exposure", con["largest_ratio"], "RATIO", good="down"), kpi("operational_losses", db.val("SELECT COALESCE(sum(gross_loss-recovered),0) FROM risk.operational_events WHERE occurred_on > core.business_date()-365"), good="down")],
            "charts": [chart("rwa_by_class", "hbar", "class", ["rwa"], c["by_class"]), chart("allowance_trend", "bar", "date", ["allowance"], trend), chart("sector_concentration", "hbar", "sector", ["exposure"], con["sectors"][:10])],
            "tables": [table("limits", [("name", "TEXT"), ("value", "LIMIT"), ("hard_limit", "LIMIT"), ("status", "STATUS")], engine.limits(db)),
                       table("largest_exposures", [("customer", "TEXT"), ("sector", "KEY"), ("exposure", "PLN"), ("ratio", "RATIO")], con["largest"][:10])]}


def _treasury(db: Db) -> dict:
    from ..fx.service import positions
    from ..treasury import service as treasury
    o, q, lad = treasury.overview(db), engine.liquidity(db), treasury.ladder(db)
    irr = engine.interest_rate_risk(db)
    return {"kpis": [kpi("available_liquidity", o["available_liquidity"]), kpi("lcr", q["lcr"], "RATIO"), kpi("loan_to_deposit", q["loan_to_deposit"], "RATIO"), kpi("funding_requirement_30d", lad["funding_requirement_30d"], good="down"),
                     kpi("interbank_placed", o["interbank_placed"]), kpi("interbank_borrowed", o["interbank_borrowed"]), kpi("securities", o["securities"]), kpi("eve_200", next(x["eve"] for x in irr["shifts"] if x["bp"] == 200))],
            "charts": [chart("liquidity_gap", "bar", "bucket", ["gap"], lad["rows"]), chart("repricing_gap", "bar", "bucket", ["gap"], irr["buckets"])],
            "tables": [table("fx_positions", [("currency", "TEXT"), ("net", "NUMBER"), ("mid", "RATE"), ("net_pln", "PLN")], [p for p in positions(db) if p["net"]]),
                       table("maturing_deals", [("reference", "TEXT"), ("kind", "KEY"), ("name", "TEXT"), ("notional", "NUMBER"), ("currency", "TEXT"), ("maturity_date", "DATE")], treasury.next_maturities(db, 30)[:15])]}


def _retail(db: Db) -> dict:
    r = db.one("""SELECT count(DISTINCT c.id) AS customers, COALESCE(sum(b.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.kind='CUSTOMER'),0) AS deposits,
          COALESCE(sum(b.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.gl_code='1210'),0) AS consumer, COALESCE(sum(b.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.gl_code='1220'),0) AS mortgages
        FROM crm.customers c LEFT JOIN core.accounts a ON a.customer_id=c.id LEFT JOIN core.account_balances b ON b.account_id=a.id WHERE c.kind='INDIVIDUAL' AND c.status='ACTIVE'""")
    mix = db.all("""SELECT p.code AS product, p.name_en, p.name_pl, count(*) AS accounts, sum(b.balance*fx.mid(a.currency,core.business_date())) AS balance FROM core.accounts a JOIN core.products p ON p.code=a.product_code JOIN core.account_balances b ON b.account_id=a.id
        WHERE a.kind='CUSTOMER' AND p.audience<>'COMPANY' AND a.status<>'CLOSED' GROUP BY 1,2,3 ORDER BY balance DESC""")
    apps = db.one("SELECT count(*) FILTER (WHERE a.status IN ('SUBMITTED','ASSESSED','IN_APPROVAL')) AS open, count(*) FILTER (WHERE a.status IN ('APPROVED','DISBURSED')) AS won, count(*) FILTER (WHERE a.status='DECLINED') AS lost FROM lending.applications a JOIN lending.products p ON p.code=a.product_code WHERE p.segment<>'CORPORATE'")
    cases = db.one("SELECT count(*) FILTER (WHERE status<>'RESOLVED') AS open, count(*) FILTER (WHERE status<>'RESOLVED' AND due_on < core.business_date()) AS late FROM crm.service_cases")
    growth = db.all("SELECT snapshot_date AS date, sum(balance_pln) FILTER (WHERE gl_code='2010') AS current_accounts, sum(balance_pln) FILTER (WHERE gl_code='2020') AS savings, sum(balance_pln) FILTER (WHERE gl_code='2030') AS term_deposits FROM accounting.daily_balances WHERE gl_code IN ('2010','2020','2030') AND snapshot_date > core.business_date()-180 GROUP BY 1 ORDER BY 1")
    branches = db.all("""SELECT b.name, b.city, count(DISTINCT c.id) AS customers, COALESCE(sum(ab.balance*fx.mid(a.currency,core.business_date())),0) AS deposits FROM org.branches b JOIN crm.customers c ON c.branch_id=b.id AND c.kind='INDIVIDUAL'
        LEFT JOIN core.accounts a ON a.customer_id=c.id AND a.kind='CUSTOMER' LEFT JOIN core.account_balances ab ON ab.account_id=a.id GROUP BY b.id ORDER BY deposits DESC LIMIT 12""")
    return {"kpis": [kpi("customers", r["customers"], "COUNT"), kpi("customer_deposits", r["deposits"]), kpi("mortgages", r["mortgages"]), kpi("consumer_loans", r["consumer"]), kpi("applications_open", apps["open"], "COUNT"),
                     kpi("approval_rate", round(apps["won"] / (apps["won"] + apps["lost"]), 4) if apps["won"] + apps["lost"] else 0, "RATIO"), kpi("cases_open", cases["open"], "COUNT", good="down"), kpi("cases_late", cases["late"], "COUNT", good="down")],
            "charts": [chart("retail_deposits", "line", "date", ["current_accounts", "savings", "term_deposits"], growth)],
            "tables": [table("product_mix", [("name", "TEXT"), ("accounts", "COUNT"), ("balance", "PLN")], mix), table("branches", [("name", "TEXT"), ("city", "TEXT"), ("customers", "COUNT"), ("deposits", "PLN")], branches)]}


def _corporate(db: Db) -> dict:
    r = db.one("""SELECT count(DISTINCT c.id) AS customers, COALESCE(sum(b.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.kind='CUSTOMER'),0) AS deposits, COALESCE(sum(b.balance*fx.mid(a.currency,core.business_date())) FILTER (WHERE a.kind='LOAN'),0) AS loans
        FROM crm.customers c LEFT JOIN core.accounts a ON a.customer_id=c.id LEFT JOIN core.account_balances b ON b.account_id=a.id WHERE c.kind='COMPANY' AND c.status='ACTIVE'""")
    trade = db.all("SELECT kind, count(*) AS n, sum(amount*fx.mid(currency,core.business_date())) AS value FROM corporate.trade_instruments WHERE status IN ('ISSUED','DOCUMENTS_PRESENTED') GROUP BY 1 ORDER BY 3 DESC")
    rcf = db.one("SELECT COALESCE(sum(l.principal*fx.mid(l.currency,core.business_date())),0) AS lim, COALESCE(sum(b.balance*fx.mid(l.currency,core.business_date())),0) AS used FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id WHERE p.revolving AND l.status='ACTIVE'")
    pipe = db.all("SELECT stage, count(*) AS n, sum(value_pln) AS value, sum(value_pln*fee_pct*probability) AS expected_fee FROM corporate.merchant_mandates WHERE stage NOT IN ('CLOSED','ABANDONED') GROUP BY 1 ORDER BY array_position(ARRAY['ORIGINATION','DUE_DILIGENCE','STRUCTURING','EXECUTION'], stage)")
    con = engine.concentration(db)
    top = db.all("""SELECT c.display_name AS name, co.industry AS sector, sum(b.balance*fx.mid(l.currency,core.business_date())) AS loans, max(l.days_past_due) AS days_past_due FROM lending.loans l JOIN crm.customers c ON c.id=l.customer_id JOIN crm.companies co ON co.customer_id=c.id
        JOIN core.account_balances b ON b.account_id=l.account_id WHERE l.status='ACTIVE' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 12""")
    return {"kpis": [kpi("customers", r["customers"], "COUNT"), kpi("customer_deposits", r["deposits"]), kpi("loan_portfolio", r["loans"]), kpi("trade_finance", sum((x["value"] for x in trade), D(0))), kpi("facility_use", round(rcf["used"] / rcf["lim"], 4) if rcf["lim"] else 0, "RATIO"),
                     kpi("advisory_pipeline", sum((x["value"] for x in pipe), D(0))), kpi("applications_open", db.val("SELECT count(*) FROM lending.applications a JOIN lending.products p ON p.code=a.product_code WHERE p.segment='CORPORATE' AND a.status IN ('SUBMITTED','ASSESSED','IN_APPROVAL')"), "COUNT"),
                     kpi("in_arrears", db.val("SELECT count(*) FROM lending.loans l JOIN lending.products p ON p.code=l.product_code WHERE p.segment='CORPORATE' AND l.status='ACTIVE' AND l.days_past_due > 0"), "COUNT", good="down")],
            "charts": [chart("sector_concentration", "hbar", "sector", ["exposure"], con["sectors"][:10]), chart("trade_by_kind", "hbar", "kind", ["value"], trade)],
            "tables": [table("largest_borrowers", [("name", "TEXT"), ("sector", "KEY"), ("loans", "PLN"), ("days_past_due", "COUNT")], top), table("pipeline", [("stage", "KEY"), ("n", "COUNT"), ("value", "PLN"), ("expected_fee", "PLN")], pipe)]}


def _compliance(db: Db) -> dict:
    k = db.all("SELECT kyc_status AS status, count(*) AS n FROM crm.customers WHERE status<>'ERASED' GROUP BY 1 ORDER BY 2 DESC")
    total = sum(x["n"] for x in k)
    a = db.one("SELECT count(*) FILTER (WHERE status IN ('OPEN','INVESTIGATING')) AS open, count(*) FILTER (WHERE status IN ('OPEN','INVESTIGATING') AND severity IN ('HIGH','CRITICAL')) AS serious, count(*) FILTER (WHERE status='REPORTED') AS reported FROM compliance.alerts")
    rules = db.all("SELECT rule_code AS rule, count(*) AS n FROM compliance.alerts GROUP BY 1 ORDER BY 2 DESC")
    risk = db.all("SELECT risk_class AS risk, count(*) AS n FROM crm.customers WHERE status<>'ERASED' GROUP BY 1 ORDER BY array_position(ARRAY['LOW','MEDIUM','HIGH','PROHIBITED','UNASSESSED'], risk_class)")
    reports = db.all("SELECT DISTINCT ON (code) code, authority, period_end, status FROM compliance.regulatory_reports ORDER BY code, period_end DESC, version DESC")
    return {"kpis": [kpi("verified_share", round(sum(x["n"] for x in k if x["status"] == "VERIFIED") / total, 4) if total else 0, "RATIO"), kpi("unverified", sum(x["n"] for x in k if x["status"] != "VERIFIED"), "COUNT", good="down"),
                     kpi("alerts_open", a["open"], "COUNT", good="down"), kpi("alerts_serious", a["serious"], "COUNT", good="down"), kpi("sar_filed", a["reported"], "COUNT"),
                     kpi("screenings_open", db.val("SELECT count(*) FROM compliance.screenings WHERE status='POTENTIAL_MATCH'"), "COUNT", good="down"), kpi("reviews_due", db.val("SELECT count(*) FROM crm.customers WHERE kyc_status='VERIFIED' AND kyc_next_review <= core.business_date()+60"), "COUNT"),
                     kpi("gdpr_open", db.val("SELECT count(*) FROM compliance.gdpr_requests WHERE status='OPEN'"), "COUNT", good="down")],
            "charts": [chart("alerts_by_rule", "hbar", "rule", ["n"], rules, "COUNT"), chart("customers_by_risk", "hbar", "risk", ["n"], risk, "COUNT")],
            "tables": [table("kyc_status", [("status", "STATUS"), ("n", "COUNT")], k), table("regulatory_reports", [("code", "TEXT"), ("authority", "TEXT"), ("period_end", "DATE"), ("status", "STATUS")], reports)]}


# ── automated reports ──
def build(db: Db, start, end) -> dict:
    out = {"balance_sheet": statements.balance_sheet(db, end), "income_statement": {k: v for k, v in statements.income_statement(db, start, end).items() if k != "accounts"},
           "payments": db.all("""SELECT rail, count(*) AS payments, round(sum(amount*fx.mid(currency, booked_on)),2) AS volume_pln FROM payments.payments WHERE booked_on BETWEEN %s AND %s AND status IN ('ACCEPTED','SENT','SETTLED') GROUP BY 1 ORDER BY 3 DESC""", (start, end))}
    if start != end:
        c, q = engine.capital(db), engine.liquidity(db)
        out["cash_flow"] = statements.cash_flow(db, start, end)
        out["risk"] = {"total_capital_ratio": c["total_capital_ratio"], "own_funds": c["own_funds"], "rwa_total": c["rwa_total"], "lcr": q["lcr"], "nsfr": q["nsfr"], "loan_to_deposit": q["loan_to_deposit"], "npl_ratio": engine.expected_credit_loss(db)["npl_ratio"]}
    return out


def store(db: Db, frequency: str, start, end) -> dict:
    code = f"MANAGEMENT_{frequency}"
    found = db.one("SELECT id, code, frequency, period_from, period_to FROM reporting.reports WHERE code=%s AND frequency=%s AND period_to=%s", (code, frequency, end))
    if found:
        return found
    r = db.insert("reporting.reports", code=code, frequency=frequency, period_from=start, period_to=end, content=build(db, start, end))
    db.audit("report.generated", "report", r["id"], code=code, period_to=end)
    return {k: r[k] for k in ("id", "code", "frequency", "period_from", "period_to")}


def automated(db: Db) -> dict:
    """Runs when a new day opens and reports on the day, month, quarter and year that just ended."""
    last = db.val("SELECT max(snapshot_date) FROM accounting.daily_balances WHERE snapshot_date < core.business_date()")
    if not last:
        return {"reports": 0}
    made = [store(db, "DAILY", last, last)]
    if last.month != db.today.month:
        end = month_end(last)
        made.append(store(db, "MONTHLY", last.replace(day=1), end))
        if last.month % 3 == 0:
            made.append(store(db, "QUARTERLY", add_months(last.replace(day=1), -2), end))
        if last.month == 12:
            made.append(store(db, "ANNUAL", last.replace(month=1, day=1), end))
    return {"reports": len(made)}

"""Risk measurement: capital, liquidity, concentration, VaR, interest-rate risk, stress tests.

These are simplified, documented implementations of the CRR standardised approaches. They give management a consistent view
of the synthetic bank; regulatory figures in production need the full rulebook and an independently validated model.
"""
import math
from decimal import Decimal

import numpy as np
import pandas as pd

from ...shared.db import Db
from ..fx import service as fx
from ..investments import service as invest
from ..lending import service as lending

D = Decimal


def _gl(db: Db) -> dict[str, float]:
    return {r["gl_code"]: float(r["v"]) for r in db.all("""SELECT a.gl_code, sum((CASE a.normal_side WHEN 'D' THEN b.debit_total-b.credit_total ELSE b.credit_total-b.debit_total END) * fx.mid(a.currency, core.business_date())) AS v
        FROM core.balances b JOIN core.accounts a ON a.id=b.account_id GROUP BY 1""")}


def own_funds(db: Db, g: dict | None = None) -> float:
    """Paid-in capital, reserves and retained earnings; current-year losses are deducted, unaudited profit is not counted."""
    g = g or _gl(db)
    result = sum(v for k, v in g.items() if k[0] == "4") - sum(v for k, v in g.items() if k[0] == "5")
    return g.get("3010", 0) + g.get("3020", 0) + g.get("3030", 0) + min(result, 0)


def _loans(db: Db) -> list[dict]:
    return db.all("""SELECT l.id, l.customer_id, c.display_name AS customer, co.industry, p.segment, p.revolving, l.stage, l.base_index, l.annual_rate, l.maturity_date, l.collateral_value,
          b.balance * fx.mid(l.currency, core.business_date()) AS exposure, (l.principal-b.balance) * fx.mid(l.currency, core.business_date()) AS undrawn, l.product_code
        FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id JOIN crm.customers c ON c.id=l.customer_id
        LEFT JOIN crm.companies co ON co.customer_id=c.id WHERE l.status='ACTIVE'""")


def capital(db: Db) -> dict:
    g, loans = _gl(db), _loans(db)
    rwa: dict[str, float] = {}

    def add(k, exposure, weight):
        rwa[k] = rwa.get(k, 0) + float(exposure) * weight
    for x in loans:
        e = float(x["exposure"])
        if x["stage"] == 3:
            add("DEFAULTED", e, 1.5)
        elif x["segment"] == "MORTGAGE":
            secured = min(e, float(x["collateral_value"]) * 0.8)
            add("MORTGAGES", secured, 0.35)
            add("MORTGAGES", e - secured, 0.75)
        else:
            add("RETAIL" if x["segment"] == "CONSUMER" else "CORPORATES", e, 0.75 if x["segment"] == "CONSUMER" else 1.0)
        if x["revolving"]:
            add("OFF_BALANCE", max(float(x["undrawn"]), 0), 0.4)
    add("RETAIL", g.get("1260", 0), 0.75)
    add("CORPORATES", g.get("1250", 0), 1.0)
    add("INSTITUTIONS", g.get("1110", 0) + g.get("1120", 0), 0.2)
    for r in db.all("SELECT s.risk_weight, sum((p.book_value+p.fair_value_adj)*fx.mid(s.currency, core.business_date())) AS v FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id WHERE quantity > 0 GROUP BY 1"):
        add("SECURITIES", r["v"], float(r["risk_weight"]))
    add("OTHER_ASSETS", g.get("1510", 0) - g.get("1520", 0) + g.get("1410", 0) + g.get("1420", 0) + max(g.get("1620", 0), 0), 1.0)
    add("OFF_BALANCE", g.get("9010", 0), 1.0)
    add("OFF_BALANCE", g.get("9020", 0), 0.2)
    funds = own_funds(db, g)
    pos = fx.positions(db)
    longs = sum(float(p["net_pln"]) for p in pos if p["net_pln"] > 0)
    shorts = -sum(float(p["net_pln"]) for p in pos if p["net_pln"] < 0)
    net_open = max(longs, shorts)
    market = net_open * 0.08 * 12.5 if net_open > 0.02 * funds else 0
    income = db.one("""SELECT COALESCE(sum(CASE g.type WHEN 'INCOME' THEN 1 ELSE -1 END * CASE WHEN e.side=g.normal_side THEN e.amount_pln ELSE -e.amount_pln END),0) AS v, count(DISTINCT e.booking_date) AS days
        FROM core.entries e JOIN core.accounts a ON a.id=e.account_id JOIN core.gl_accounts g ON g.code=a.gl_code JOIN core.journals j ON j.id=e.journal_id
        WHERE g.line IN ('INTEREST_INCOME','INTEREST_EXPENSE','FEE_INCOME','FEE_EXPENSE','TRADING_RESULT') AND e.booking_date > core.business_date()-365 AND j.kind<>'YEAR_END_CLOSE'""")
    annual = float(income["v"]) * 250 / max(income["days"], 1) if income["days"] else 0
    operational = max(annual, 0) * 0.12 * 12.5
    credit = sum(rwa.values())
    total = credit + market + operational
    assets = sum(v for k, v in g.items() if k[0] == "1" and k not in ("1290", "1520")) - g.get("1290", 0) - g.get("1520", 0)
    return {"own_funds": round(funds, 2), "cet1": round(funds, 2), "rwa_credit": round(credit, 2), "rwa_market": round(market, 2), "rwa_operational": round(operational, 2), "rwa_total": round(total, 2),
            "by_class": [{"class": k, "rwa": round(v, 2)} for k, v in sorted(rwa.items(), key=lambda x: -x[1])], "total_capital_ratio": round(funds / total, 6) if total else 0,
            "leverage_ratio": round(funds / assets, 6) if assets else 0, "net_open_fx": round(net_open, 2), "requirement": 0.08, "combined_buffer": 0.04, "surplus": round(funds - total * 0.12, 2)}


def liquidity(db: Db, runoff_pct: float = 0, haircut: float = 0) -> dict:
    """LCR and NSFR with the standard run-off, inflow and stability factors."""
    g = _gl(db)
    lvl = {r["hqla_level"]: float(r["v"]) for r in db.all("SELECT s.hqla_level, sum((p.book_value+p.fair_value_adj)*fx.mid(s.currency, core.business_date())) AS v FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id WHERE quantity > 0 GROUP BY 1") if r["hqla_level"]}
    cash = g.get("1010", 0) + g.get("1020", 0) + g.get("1130", 0)
    hqla = cash + (lvl.get("L1", 0) + 0.85 * lvl.get("L2A", 0) + 0.5 * lvl.get("L2B", 0)) * (1 - haircut)
    dep = db.one("""SELECT COALESCE(sum(v) FILTER (WHERE kind='INDIVIDUAL' AND NOT term),0) AS retail, COALESCE(sum(v) FILTER (WHERE kind='INDIVIDUAL' AND term AND near),0) AS retail_term, COALESCE(sum(v) FILTER (WHERE kind='COMPANY' AND NOT term),0) AS corp,
          COALESCE(sum(v) FILTER (WHERE kind='COMPANY' AND term AND near),0) AS corp_term, COALESCE(sum(v) FILTER (WHERE term AND NOT near),0) AS longer, COALESCE(sum(v),0) AS total,
          COALESCE(sum(v) FILTER (WHERE kind='INDIVIDUAL'),0) AS all_retail, COALESCE(sum(v) FILTER (WHERE kind='COMPANY'),0) AS all_corp
        FROM (SELECT c.kind, a.matures_on IS NOT NULL AS term, COALESCE(a.matures_on <= core.business_date()+30, false) AS near, b.balance * fx.mid(a.currency, core.business_date()) AS v
              FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id JOIN crm.customers c ON c.id=a.customer_id WHERE a.kind='CUSTOMER') x""")
    d = {k: float(v) for k, v in dep.items()}
    ib = db.one("SELECT COALESCE(sum(notional*fx.mid(currency,core.business_date())) FILTER (WHERE kind='MM_BORROWING'),0) AS o, COALESCE(sum(notional*fx.mid(currency,core.business_date())) FILTER (WHERE kind='MM_PLACEMENT'),0) AS i FROM treasury.deals WHERE status='ACTIVE' AND maturity_date <= core.business_date()+30")
    extra = runoff_pct / 100
    outflows = {"RETAIL_DEPOSITS": d["retail"] * max(0.07, extra) + d["retail_term"] * max(0.10, extra), "CORPORATE_DEPOSITS": d["corp"] * max(0.30, extra) + d["corp_term"] * max(0.40, extra),
                "INTERBANK": float(ib["o"]), "COMMITMENTS": g.get("9030", 0) * 0.10 + (g.get("9010", 0) + g.get("9020", 0)) * 0.05, "TRANSIT": g.get("2210", 0)}
    repay = db.val("SELECT COALESCE(sum((s.principal+s.interest-s.paid_principal-s.paid_interest)*fx.mid(l.currency,core.business_date())),0) FROM lending.schedule s JOIN lending.loans l ON l.id=s.loan_id WHERE l.status='ACTIVE' AND l.stage<3 AND s.status<>'PAID' AND s.due_date <= core.business_date()+30")
    inflows = {"LOAN_REPAYMENTS": float(repay) * 0.5, "INTERBANK": float(ib["i"]), "NOSTRO": g.get("1110", 0)}
    out, inn = sum(outflows.values()), sum(inflows.values())
    net = out - min(inn, 0.75 * out)
    loans = _loans(db)
    near = sum(float(x["exposure"]) for x in loans if (x["maturity_date"] - db.today).days <= 365)
    mort = sum(float(x["exposure"]) for x in loans if x["segment"] == "MORTGAGE" and (x["maturity_date"] - db.today).days > 365)
    other = sum(float(x["exposure"]) for x in loans) - near - mort
    asf = own_funds(db, g) + g.get("2410", 0) + 0.92 * d["all_retail"] + 0.5 * d["all_corp"]
    secs = sum(g.get(k, 0) for k in ("1310", "1320", "1330", "1390"))
    rsf = 0.05 * lvl.get("L1", 0) + 0.5 * max(secs - lvl.get("L1", 0), 0) + 0.5 * near + 0.65 * mort + 0.85 * other + 0.5 * (g.get("1250", 0) + g.get("1260", 0)) + 0.15 * (g.get("1110", 0) + g.get("1120", 0)) + g.get("1510", 0) - g.get("1520", 0) + 0.05 * g.get("9030", 0)
    gross_loans = sum(g.get(k, 0) for k in ("1210", "1220", "1230", "1240", "1250", "1260"))
    return {"hqla": round(hqla, 2), "outflows": [{"item": k, "amount": round(v, 2)} for k, v in outflows.items()], "inflows": [{"item": k, "amount": round(v, 2)} for k, v in inflows.items()], "net_outflow": round(net, 2),
            "lcr": round(hqla / net, 4) if net else 99, "asf": round(asf, 2), "rsf": round(rsf, 2), "nsfr": round(asf / rsf, 4) if rsf else 99, "loan_to_deposit": round(gross_loans / d["total"], 4) if d["total"] else 0,
            "liquid_assets_ratio": round(hqla / d["total"], 4) if d["total"] else 0}


def concentration(db: Db) -> dict:
    funds, loans = own_funds(db), _loans(db)
    names: dict[int, dict] = {}
    sectors: dict[str, float] = {}
    for x in loans:
        n = names.setdefault(x["customer_id"], {"customer_id": x["customer_id"], "customer": x["customer"], "sector": x["industry"], "exposure": 0.0})
        n["exposure"] += float(x["exposure"]) + (max(float(x["undrawn"]), 0) if x["revolving"] else 0)
        if x["segment"] == "CORPORATE":
            sectors[x["industry"] or "OTHER"] = sectors.get(x["industry"] or "OTHER", 0) + float(x["exposure"])
    top, total = sorted(names.values(), key=lambda n: -n["exposure"])[:15], sum(sectors.values())
    for n in top:
        n["ratio"] = round(n["exposure"] / funds, 6) if funds else 0
        n["exposure"] = round(n["exposure"], 2)
    all_loans = sum(n["exposure"] for n in names.values())
    return {"own_funds": round(funds, 2), "largest": top, "largest_ratio": top[0]["ratio"] if top else 0, "sectors": [{"sector": k, "exposure": round(v, 2), "share": round(v / total, 4)} for k, v in sorted(sectors.items(), key=lambda x: -x[1])],
            "largest_sector_share": round(max(sectors.values()) / total, 4) if total else 0, "hhi": round(sum((n["exposure"] / all_loans) ** 2 for n in names.values()), 6) if all_loans else 0}


def value_at_risk(db: Db, confidence: float = 0.99, horizon: int = 10, window: int = 250) -> dict:
    """Historical simulation on the FX position and the securities book, with a parametric cross-check."""
    fxp = {p["currency"]: float(p["net_pln"]) for p in fx.positions(db) if p["net_pln"]}
    pos = invest.positions(db)
    rates = pd.DataFrame(db.all("SELECT rate_date AS d, currency AS k, mid::float AS v FROM fx.rates WHERE rate_date > core.business_date()-%s AND rate_date <= core.business_date()", (int(window * 1.5),)))
    prices = pd.DataFrame(db.all("SELECT price_date AS d, security_id AS k, price::float AS v FROM invest.prices WHERE price_date > core.business_date()-%s AND price_date <= core.business_date() AND security_id = ANY(%s)", (int(window * 1.5), [p["id"] for p in pos])))

    def pnl(frame, exposure):
        if not len(frame) or not exposure:
            return None
        t = frame.pivot(index="d", columns="k", values="v").sort_index().ffill().pct_change().dropna(how="all").fillna(0)
        return (t * pd.Series(exposure)).sum(axis=1)
    sec: dict[int, float] = {}
    for p in pos:
        sec[p["id"]] = sec.get(p["id"], 0) + float(p["market_value_pln"])
    parts = {"FX": pnl(rates, fxp), "SECURITIES": pnl(prices, sec)}
    parts = {k: v for k, v in parts.items() if v is not None and len(v) > 10}
    if not parts:
        return {"var_1d": 0, "var_10d": 0, "expected_shortfall_1d": 0, "parametric_1d": 0, "observations": 0, "components": [], "series": [], "confidence": confidence, "horizon": horizon, "to_own_funds": 0}
    total = pd.concat(parts, axis=1).fillna(0).sum(axis=1).tail(window)
    q = float(np.quantile(total, 1 - confidence))
    tail = total[total <= q]
    var = max(-q, 0)
    z = {0.95: 1.6449, 0.975: 1.96, 0.99: 2.3263}.get(confidence, 2.3263)
    funds = own_funds(db)
    return {"var_1d": round(var, 2), "var_10d": round(var * math.sqrt(horizon), 2), "expected_shortfall_1d": round(-float(tail.mean()), 2) if len(tail) else var, "parametric_1d": round(z * float(total.std()) - float(total.mean()), 2), "observations": len(total),
            "confidence": confidence, "horizon": horizon, "components": [{"component": k, "var_1d": round(max(-float(np.quantile(v.tail(window), 1 - confidence)), 0), 2)} for k, v in parts.items()],
            "exceptions": int((total < -var).sum()), "to_own_funds": round(var * math.sqrt(horizon) / funds, 6) if funds else 0, "series": [{"date": d, "pnl": round(float(v), 2)} for d, v in total.items()]}


IRR_BUCKETS = [(30, "≤1M"), (90, "1-3M"), (180, "3-6M"), (365, "6-12M"), (1095, "1-3Y"), (1825, "3-5Y"), (3650, "5-10Y"), (10**6, ">10Y")]


def interest_rate_risk(db: Db) -> dict:
    """Repricing gap, change in economic value (EVE) and in 12-month net interest income (NII)."""
    a, liab = np.zeros(len(IRR_BUCKETS)), np.zeros(len(IRR_BUCKETS))

    def put(arr, days, v):
        arr[next(i for i, (n, _) in enumerate(IRR_BUCKETS) if days <= n)] += float(v)
    for x in _loans(db):
        if x["base_index"]:
            put(a, 90, x["exposure"])
    for r in db.all("""SELECT s.due_date, sum((s.principal-s.paid_principal)*fx.mid(l.currency,core.business_date())) AS v FROM lending.schedule s JOIN lending.loans l ON l.id=s.loan_id
            WHERE l.status='ACTIVE' AND l.base_index IS NULL AND s.status<>'PAID' GROUP BY 1"""):
        put(a, (r["due_date"] - db.today).days, r["v"])
    for r in db.all("SELECT s.maturity, sum((p.book_value+p.fair_value_adj)*fx.mid(s.currency,core.business_date())) AS v FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id WHERE quantity>0 AND s.maturity IS NOT NULL GROUP BY 1"):
        put(a, (r["maturity"] - db.today).days, r["v"])
    for r in db.all("SELECT * , notional*fx.mid(currency,core.business_date()) AS v FROM treasury.deals WHERE status='ACTIVE'"):
        days = (r["maturity_date"] - db.today).days
        if r["kind"] == "IRS":
            put(liab if r["pay_fixed"] else a, days, r["v"])
            put(a if r["pay_fixed"] else liab, 90, r["v"])
        else:
            put(liab if r["kind"] == "MM_BORROWING" else a, days, r["v"])
    for r in db.all("""SELECT a.matures_on, p.family, sum(b.balance*fx.mid(a.currency,core.business_date())) AS v FROM core.accounts a JOIN core.products p ON p.code=a.product_code JOIN core.account_balances b ON b.account_id=a.id
            WHERE a.kind='CUSTOMER' AND a.status<>'CLOSED' GROUP BY 1,2"""):
        if r["matures_on"]:
            put(liab, (r["matures_on"] - db.today).days, r["v"])
        elif r["family"] == "SAVINGS":
            put(liab, 30, r["v"])
        else:  # current accounts: behavioural replication over up to five years
            for days, share in ((30, 0.2), (365, 0.2), (1095, 0.3), (1825, 0.3)):
                put(liab, days, float(r["v"]) * share)
    mids = [0.04, 0.17, 0.38, 0.75, 2, 4, 7.5, 15]
    gap = a - liab

    def eve(shift):
        return float(sum(g * ((1 + 0.045 + shift) ** -t - (1 + 0.045) ** -t) for g, t in zip(gap, mids, strict=True)))

    def nii(shift):
        return float(sum(g * shift * (1 - t) for g, t in zip(gap[:4], mids[:4], strict=True)))
    funds = own_funds(db)
    return {"buckets": [{"bucket": b, "assets": round(float(x), 2), "liabilities": round(float(y), 2), "gap": round(float(x - y), 2)} for (_, b), x, y in zip(IRR_BUCKETS, a, liab, strict=True)],
            "shifts": [{"bp": bp, "eve": round(eve(bp / 10000), 2), "eve_ratio": round(eve(bp / 10000) / funds, 6) if funds else 0, "nii": round(nii(bp / 10000), 2)} for bp in (-200, -100, 100, 200)]}


def expected_credit_loss(db: Db) -> dict:
    rows = lending.expected_loss(db)
    seg: dict[tuple, dict] = {}
    for r in rows:
        s = seg.setdefault((r["segment"], r["stage"]), {"segment": r["segment"], "stage": r["stage"], "loans": 0, "ead": 0.0, "ecl": 0.0, "pd_sum": 0.0, "lgd_sum": 0.0})
        e = float(r["ead"] * r["mid"])
        s["loans"] += 1
        s["ead"] += e
        s["ecl"] += float(r["ecl_pln"])
        s["pd_sum"] += float(r["pd"]) * e
        s["lgd_sum"] += float(r["lgd"]) * e
    out = []
    for s in sorted(seg.values(), key=lambda x: (x["segment"], x["stage"])):
        pd_, lgd = s.pop("pd_sum"), s.pop("lgd_sum")
        out.append({**{k: round(v, 2) if isinstance(v, float) else v for k, v in s.items()}, "pd": round(pd_ / s["ead"], 6) if s["ead"] else 0, "lgd": round(lgd / s["ead"], 6) if s["ead"] else 0, "coverage": round(s["ecl"] / s["ead"], 6) if s["ead"] else 0})
    ead, ecl = sum(x["ead"] for x in out), sum(x["ecl"] for x in out)
    return {"segments": out, "ead": round(ead, 2), "ecl": round(ecl, 2), "npl_ratio": round(sum(x["ead"] for x in out if x["stage"] == 3) / ead, 6) if ead else 0,
            "largest": sorted([{k: r[k] for k in ("id", "number", "customer", "stage", "pd", "lgd", "ead", "currency", "ecl_pln")} for r in rows], key=lambda r: -r["ecl_pln"])[:15]}


def stress_base(db: Db) -> dict:
    """The unstressed figures; computed once when several scenarios are compared."""
    return {"capital": capital(db), "ecl": float(sum(r["ecl_pln"] for r in lending.expected_loss(db))), "book": invest.positions(db), "fx": sum(float(p["net_pln"]) for p in fx.positions(db)), "irr": interest_rate_risk(db), "liquidity": liquidity(db)}


def stress(db: Db, s: dict, base: dict | None = None) -> dict:
    """Combined effect of a scenario on result, capital and liquidity, before any management action."""
    base = base or stress_base(db)
    base_cap, base_ecl, book, irr, liq0 = base["capital"], base["ecl"], base["book"], base["irr"], base["liquidity"]
    new_ecl = float(sum(r["ecl_pln"] for r in lending.expected_loss(db, s["pd_multiplier"], s["property_pct"])))
    shift = s["rate_bp"] / 10000
    bonds = equity = 0.0
    for p in book:
        v = float(p["market_value_pln"])
        if p["kind"] == "EQUITY":
            equity += v * s["equity_pct"] / 100
        elif p.get("modified"):
            bonds += v * (-p["modified"] * shift + 0.5 * p["convexity"] * shift ** 2)
    fx_result = base["fx"] * s["fx_pct"] / 100
    nii = float(np.interp(s["rate_bp"], [x["bp"] for x in irr["shifts"]], [x["nii"] for x in irr["shifts"]])) if s["rate_bp"] else 0.0
    if abs(s["rate_bp"]) > 200:
        nii = nii * abs(s["rate_bp"]) / 200
    effects = {"CREDIT_LOSSES": -(new_ecl - base_ecl), "BOND_REVALUATION": bonds, "EQUITY_REVALUATION": equity, "FX_RESULT": fx_result, "NET_INTEREST_INCOME": nii}
    total = sum(effects.values())
    funds = base_cap["own_funds"] + min(total, 0)
    liq = liquidity(db, s["deposit_runoff_pct"], max(-bonds / sum((float(p["market_value_pln"]) for p in book), 0.0), 0) if book else 0)
    return {"shocks": s, "effects": [{"effect": k, "amount": round(v, 2)} for k, v in effects.items()], "total": round(total, 2), "own_funds_before": base_cap["own_funds"], "own_funds_after": round(funds, 2),
            "capital_ratio_before": base_cap["total_capital_ratio"], "capital_ratio_after": round(funds / base_cap["rwa_total"], 6) if base_cap["rwa_total"] else 0, "lcr_before": liq0["lcr"], "lcr_after": liq["lcr"],
            "passes": funds / base_cap["rwa_total"] >= 0.08 and liq["lcr"] >= 1 if base_cap["rwa_total"] else True}


def limits(db: Db) -> list[dict]:
    from ..treasury.service import counterparty_use
    cap, liq, con, ecl = capital(db), liquidity(db), concentration(db), expected_credit_loss(db)
    irr = next(x for x in interest_rate_risk(db)["shifts"] if x["bp"] == 200)
    use = max((float(c["used"] / c["limit_pln"]) for c in counterparty_use(db) if c["limit_pln"]), default=0)
    v = {"CAR": cap["total_capital_ratio"], "LCR": liq["lcr"], "NSFR": liq["nsfr"], "LDR": liq["loan_to_deposit"], "NPL": ecl["npl_ratio"], "SINGLE_NAME": con["largest_ratio"], "SECTOR": con["largest_sector_share"],
         "FX_NET_OPEN": cap["net_open_fx"] / cap["own_funds"] if cap["own_funds"] else 0, "VAR_10D": value_at_risk(db)["to_own_funds"], "EVE_200": abs(irr["eve_ratio"]), "CPTY_USE": use,
         "OP_LOSS": float(db.val("SELECT COALESCE(sum(gross_loss-recovered),0) FROM risk.operational_events WHERE occurred_on > core.business_date()-365"))}
    out = []
    for r in db.all("SELECT * FROM risk.limits ORDER BY category, code"):
        x, warn, hard = v[r["code"]], float(r["warning"]), float(r["hard_limit"])
        bad = (lambda t, x=x: x > t) if r["direction"] == "MAX" else (lambda t, x=x: x < t)
        out.append({**r, "value": round(x, 6), "status": "BREACH" if bad(hard) else "WARNING" if bad(warn) else "OK"})
    return out

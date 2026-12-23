"""Money-market deals, swaps, liquidity ladder and treasury limits."""
from datetime import timedelta
from decimal import Decimal

import numpy as np

from ...shared import approvals, ledger
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import cr, dr, gl, leg, post
from ...shared.money import rnd

D = Decimal
BUCKETS = [("OVERNIGHT", 1), ("D7", 7), ("D30", 30), ("D90", 90), ("D180", 180), ("Y1", 365), ("Y3", 1095), ("Y5", 1825), ("OVER_Y5", 100000)]
ASSET_GL = {"MM_PLACEMENT": "1120", "NBP_BILL": "1130"}
INCOME_GL = {"MM_PLACEMENT": "4030", "NBP_BILL": "4020"}


def nostro(db: Db, ccy: str) -> int:
    return gl(db, "1020" if ccy == "PLN" else "1110", ccy)


def curve_rate(db: Db, curve: str, days: int, on=None) -> float:
    """Linear interpolation on the latest curve."""
    pts = db.all("""SELECT tenor_days, rate FROM treasury.curves WHERE curve=%s AND curve_date=(SELECT max(curve_date) FROM treasury.curves WHERE curve=%s AND curve_date <= %s) ORDER BY 1""", (curve, curve, on or db.today))
    if not pts:
        raise DomainError("RATE_UNAVAILABLE", curve=curve)
    return float(np.interp(days, [p["tenor_days"] for p in pts], [float(p["rate"]) for p in pts]))


def counterparty_use(db: Db) -> list[dict]:
    return db.all("""SELECT c.*, COALESCE(sum(CASE WHEN d.kind='IRS' THEN d.notional*0.01 + GREATEST(d.fair_value,0) WHEN d.kind='MM_BORROWING' THEN 0 ELSE d.notional END * fx.mid(d.currency, core.business_date())), 0) AS used
        FROM treasury.counterparties c LEFT JOIN treasury.deals d ON d.counterparty_id=c.id AND d.status IN ('ACTIVE','IN_APPROVAL') GROUP BY c.id ORDER BY used DESC""")


def propose(db: Db, d: dict) -> dict:
    cp = db.need("SELECT * FROM treasury.counterparties WHERE id=%s FOR UPDATE", (d["counterparty_id"],))
    if d["start_date"] < db.today:
        raise DomainError("VALIDATION", field="start_date")
    amount_pln = ledger.to_pln(db, d["notional"], d["currency"])
    if d["kind"] != "MM_BORROWING":
        used = next(c["used"] for c in counterparty_use(db) if c["id"] == cp["id"])
        add = amount_pln * D("0.01") if d["kind"] == "IRS" else amount_pln
        if used + add > cp["limit_pln"]:
            raise DomainError("LIMIT_BREACH", limit="COUNTERPARTY", counterparty=cp["name"], limit_pln=cp["limit_pln"], used_pln=used)
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM treasury.deals")
    deal = db.insert("treasury.deals", reference=f"TR{db.today:%y}{n:06d}", created_by=db.user_id, **d)
    approvals.request(db, "treasury.deal", "treasury_deal", deal["id"], f"{deal['reference']} · {d['kind']} · {cp['name']} · {d['notional']} {d['currency']} @ {d['rate'] * 100:.3f}%", "treasury.approve", amount_pln=amount_pln)
    db.audit("treasury.deal_entered", "treasury_deal", deal["id"], kind=d["kind"], notional=d["notional"], currency=d["currency"])
    return deal


def _reject(db: Db, req: dict, comment):
    db.exec("UPDATE treasury.deals SET status='REJECTED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("treasury.deal", on_reject=_reject)
def _activate(db: Db, req: dict):
    d = db.need("SELECT * FROM treasury.deals WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    j = None
    ccy = d["currency"]
    if d["kind"] in ASSET_GL:
        j = post(db, "TREASURY", f"{d['reference']} uruchomienie", [dr(gl(db, ASSET_GL[d["kind"]], ccy), d["notional"], ccy), cr(nostro(db, ccy), d["notional"], ccy)], f"deal:{d['id']}:start", reference=d["reference"])
    elif d["kind"] == "MM_BORROWING":
        j = post(db, "TREASURY", f"{d['reference']} uruchomienie", [dr(nostro(db, ccy), d["notional"], ccy), cr(gl(db, "2110", ccy), d["notional"], ccy)], f"deal:{d['id']}:start", reference=d["reference"])
    db.exec("UPDATE treasury.deals SET status='ACTIVE', journal_id=%s WHERE id=%s", (j["id"] if j else None, d["id"]))
    db.audit("treasury.deal_approved", "treasury_deal", d["id"])


def accrue(db: Db, until) -> dict:
    n = 0
    for d in db.all("SELECT * FROM treasury.deals WHERE status='ACTIVE' AND kind<>'IRS' ORDER BY id"):
        days = (min(until, d["maturity_date"]) - max(db.today, d["start_date"])).days
        if days <= 0:
            continue
        amount = d["notional"] * d["rate"] * days / (365 if d["currency"] in ("PLN", "GBP") else 360)
        db.exec("UPDATE treasury.deals SET accrued=accrued+%s WHERE id=%s", (amount, d["id"]))
        debit, credit = ("5020", "2310") if d["kind"] == "MM_BORROWING" else ("1410", INCOME_GL[d["kind"]])
        ledger.accrue(db, "treasury", debit, credit, d["currency"], amount, f"Odsetki {d['reference']}", f"accr:deal:{d['id']}:{db.today}")
        n += 1
    return {"deals": n}


def mature(db: Db) -> dict:
    n = 0
    for d in db.all("SELECT * FROM treasury.deals WHERE status='ACTIVE' AND maturity_date <= %s ORDER BY id FOR UPDATE", (db.today,)):
        ccy, interest = d["currency"], rnd(d["accrued"], d["currency"])
        if d["kind"] in ASSET_GL:
            entries = [dr(nostro(db, ccy), d["notional"] + interest, ccy), cr(gl(db, ASSET_GL[d["kind"]], ccy), d["notional"], ccy)] + ([cr(gl(db, "1410", ccy), interest, ccy)] if interest else [])
        elif d["kind"] == "MM_BORROWING":
            entries = [dr(gl(db, "2110", ccy), d["notional"], ccy), cr(nostro(db, ccy), d["notional"] + interest, ccy)] + ([dr(gl(db, "2310", ccy), interest, ccy)] if interest else [])
        else:
            entries = []
        if entries:
            post(db, "TREASURY", f"{d['reference']} zapadalność", entries, f"deal:{d['id']}:mature", reference=d["reference"])
        db.exec("UPDATE treasury.deals SET status='MATURED' WHERE id=%s", (d["id"],))
        db.audit("treasury.deal_matured", "treasury_deal", d["id"], interest=interest)
        n += 1
    return {"matured": n}


def swap_value(db: Db, d: dict, shift: float = 0) -> float:
    """Fair value of a fixed-for-floating swap on a single curve, annual fixed payments."""
    years = max((d["maturity_date"] - db.today).days, 0) / 365
    if years <= 0:
        return 0.0
    curve = f"{d['currency']}_SWAP"
    times = [years - i for i in range(int(years) + 1) if years - i > 0][::-1]
    dfs = [(1 + curve_rate(db, curve, int(t * 365)) + shift) ** -t for t in times]
    fixed = sum(float(d["rate"]) * min(t, 1 if i else times[0]) * df for i, (t, df) in enumerate(zip(times, dfs, strict=True)))
    return float(d["notional"]) * ((1 - dfs[-1]) - fixed) * (1 if d["pay_fixed"] else -1)


def revalue_swaps(db: Db) -> dict:
    total = D(0)
    for d in db.all("SELECT * FROM treasury.deals WHERE status='ACTIVE' AND kind='IRS' ORDER BY id"):
        fv = rnd(D(str(swap_value(db, d))), d["currency"])
        diff = fv - d["fair_value"]
        if diff:
            ccy = d["currency"]
            entries = [dr(gl(db, "1620", ccy), diff, ccy), *leg(db, "C", "4230", diff, ccy)] if diff > 0 else [*leg(db, "D", "4230", -diff, ccy), cr(gl(db, "1620", ccy), -diff, ccy)]
            post(db, "REVALUATION", f"Wycena {d['reference']}", entries, f"irs:{d['id']}:{db.today}", reference=d["reference"])
            db.exec("UPDATE treasury.deals SET fair_value=%s WHERE id=%s", (fv, d["id"]))
        total += fv
    return {"fair_value": total}


# ── liquidity ladder ──
CORE_SHARE = D("0.90")  # behavioural assumption: share of sight deposits that is stable


def ladder(db: Db, behavioural: bool = True) -> dict:
    """Contractual cash flows by residual maturity. Behavioural view places the stable part of sight deposits over five years."""
    today, rows = db.today, {b: {"bucket": b, "days": n, "loans": D(0), "securities": D(0), "interbank_assets": D(0), "liquid": D(0), "deposits": D(0), "interbank_liabilities": D(0), "bonds_issued": D(0)} for b, n in BUCKETS}

    def put(days, col, amount):
        rows[next(b for b, n in BUCKETS if days <= n)][col] += amount or 0
    for r in db.all("""SELECT s.due_date, sum((s.principal-s.paid_principal) * fx.mid(l.currency, %s)) AS v FROM lending.schedule s JOIN lending.loans l ON l.id=s.loan_id
            WHERE l.status='ACTIVE' AND s.status<>'PAID' AND l.stage<3 GROUP BY 1""", (today,)):
        put(max((r["due_date"] - today).days, 1), "loans", r["v"])
    for r in db.all("""SELECT l.maturity_date, sum(b.balance * fx.mid(l.currency, %s)) AS v FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id
            WHERE l.status='ACTIVE' AND p.revolving GROUP BY 1""", (today,)):
        put(max((r["maturity_date"] - today).days, 1), "loans", r["v"])
    for r in db.all("""SELECT s.maturity, s.hqla_level, sum((p.book_value+p.fair_value_adj) * fx.mid(s.currency, %s)) AS v FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id WHERE p.quantity > 0 GROUP BY 1,2""", (today,)):
        put(30 if r["maturity"] is None else max((r["maturity"] - today).days, 1), "securities", r["v"])
    for r in db.all("SELECT kind, maturity_date, sum(notional * fx.mid(currency, %s)) AS v FROM treasury.deals WHERE status='ACTIVE' AND kind<>'IRS' GROUP BY 1,2", (today,)):
        put(max((r["maturity_date"] - today).days, 1), "interbank_liabilities" if r["kind"] == "MM_BORROWING" else "interbank_assets", r["v"])
    put(1, "liquid", db.val("SELECT COALESCE(sum((b.debit_total-b.credit_total) * fx.mid(a.currency, %s)),0) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code IN ('1010','1020','1110')", (today,)))
    for r in db.all("""SELECT a.matures_on, sum(b.balance * fx.mid(a.currency, %s)) AS v FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id WHERE a.kind='CUSTOMER' AND a.status<>'CLOSED' GROUP BY 1""", (today,)):
        if r["matures_on"]:
            put(max((r["matures_on"] - today).days, 1), "deposits", r["v"])
        elif not behavioural:
            put(1, "deposits", r["v"])
        else:
            put(1, "deposits", r["v"] * (1 - CORE_SHARE))
            for days, share in ((365, D("0.20")), (1095, D("0.35")), (1825, D("0.45"))):
                put(days, "deposits", r["v"] * CORE_SHARE * share)
    put(1825, "bonds_issued", db.val("SELECT COALESCE(sum(b.credit_total-b.debit_total),0) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code='2410'"))
    cumulative, out = D(0), []
    for b, _ in BUCKETS:
        r = rows[b]
        r["inflow"] = r["loans"] + r["securities"] + r["interbank_assets"] + r["liquid"]
        r["outflow"] = r["deposits"] + r["interbank_liabilities"] + r["bonds_issued"]
        r["gap"] = r["inflow"] - r["outflow"]
        cumulative += r["gap"]
        r["cumulative"] = cumulative
        out.append({k: (round(v, 2) if isinstance(v, D) else v) for k, v in r.items()})
    return {"rows": out, "behavioural": behavioural, "core_share": CORE_SHARE, "funding_requirement_30d": round(max(D(0), -min(r["cumulative"] for r in out[:3])), 2)}


def overview(db: Db) -> dict:
    g = {r["gl_code"]: r["v"] for r in db.all("""SELECT a.gl_code, sum((b.debit_total-b.credit_total) * fx.mid(a.currency, core.business_date())) AS v FROM core.balances b JOIN core.accounts a ON a.id=b.account_id GROUP BY 1""")}

    def s(*codes, sign=1):
        return round(sign * sum((g.get(c) or D(0) for c in codes), D(0)), 2)
    return {"total_deposits": s("2010", "2020", "2030", "2040", "2050", sign=-1), "total_lending": s("1210", "1220", "1230", "1240", "1250", "1260"), "cash": s("1010"), "nbp_account": s("1020"), "nostro": s("1110"),
            "interbank_placed": s("1120"), "nbp_bills": s("1130"), "interbank_borrowed": s("2110", sign=-1), "securities": s("1310", "1320", "1330", "1390"),
            "available_liquidity": s("1010", "1020", "1110", "1130") + round(db.val("SELECT COALESCE(sum((p.book_value+p.fair_value_adj)*fx.mid(s.currency, core.business_date())),0) FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id WHERE s.hqla_level IS NOT NULL"), 2)}


def run_scenario(db: Db, rate_bp: float, fx_pct: float, runoff_pct: float) -> dict:
    from ..risk import engine
    return engine.stress(db, {"rate_bp": rate_bp, "fx_pct": fx_pct, "deposit_runoff_pct": runoff_pct, "pd_multiplier": 1, "property_pct": 0, "equity_pct": 0})


def next_maturities(db: Db, days: int = 30) -> list[dict]:
    return db.all("SELECT d.reference, d.kind, c.name, d.currency, d.notional, d.rate, d.maturity_date FROM treasury.deals d JOIN treasury.counterparties c ON c.id=d.counterparty_id WHERE d.status='ACTIVE' AND d.maturity_date <= %s ORDER BY d.maturity_date", (db.today + timedelta(days=days),))

"""Securities trading for the bank's own book, valuation, performance and bond issuance."""
from decimal import ROUND_DOWN, Decimal

import numpy as np
import pandas as pd

from ...shared import approvals, ledger
from ...shared.calendar import add_months
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import cr, dr, gl, leg, post
from ...shared.money import rnd
from ...shared.validators import isin_check_digit
from ..treasury.service import nostro
from . import bondmath

D = Decimal
ASSET_GL = {"GOVERNMENT_BOND": "1310", "TREASURY_BILL": "1310", "CORPORATE_BOND": "1320", "EQUITY": "1330"}


def latest_price(db: Db, security_id: int) -> Decimal:
    p = db.val("SELECT price FROM invest.prices WHERE security_id=%s AND price_date <= %s ORDER BY price_date DESC LIMIT 1", (security_id, db.today))
    if p is None:
        raise DomainError("RATE_UNAVAILABLE", security=security_id)
    return p


def value(s: dict, quantity: Decimal, price: Decimal, settle) -> tuple[Decimal, Decimal]:
    """Clean market value and accrued interest."""
    if s["kind"] == "EQUITY":
        return rnd(quantity * price, s["currency"]), D(0)
    face = quantity * s["face_value"]
    accrued = 0.0
    if s["frequency"]:
        accrued, _ = bondmath.cash_flows(settle, s["maturity"], float(s["coupon"]), s["frequency"])
    return rnd(face * price / 100, s["currency"]), rnd(face * D(str(accrued)) / 100, s["currency"])


def analytics(s: dict, price: Decimal, settle) -> dict:
    if s["kind"] == "EQUITY" or s["maturity"] <= settle:
        return {}
    y = bondmath.yield_to_maturity(settle, s["maturity"], float(s["coupon"]), s["frequency"], float(price))
    r = bondmath.price(settle, s["maturity"], float(s["coupon"]), s["frequency"], y)
    return {k: round(r[k], 6) for k in ("clean", "dirty", "accrued", "ytm", "macaulay", "modified", "convexity", "dv01")}


def propose_trade(db: Db, portfolio_id: int, security_id: int, side: str, quantity: Decimal, price: Decimal | None) -> dict:
    s = db.need("SELECT * FROM invest.securities WHERE id=%s", (security_id,))
    pf = db.need("SELECT * FROM invest.portfolios WHERE id=%s", (portfolio_id,))
    if s["maturity"] and s["maturity"] <= db.today:
        raise DomainError("INVALID_STATE", maturity=s["maturity"])
    if pf["purpose"] == "LIQUIDITY" and s["hqla_level"] is None:
        raise DomainError("LIMIT_BREACH", limit="LIQUIDITY_PORTFOLIO_HQLA_ONLY")
    price = price or latest_price(db, security_id)
    if side == "SELL":
        held = db.val("SELECT quantity FROM invest.positions WHERE portfolio_id=%s AND security_id=%s", (portfolio_id, security_id)) or D(0)
        if held < quantity:
            raise DomainError("INSUFFICIENT_POSITION", held=held)
    gross, accrued = value(s, quantity, price, db.today)
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM invest.trades")
    t = db.insert("invest.trades", reference=f"SEC{db.today:%y}{n:06d}", portfolio_id=portfolio_id, security_id=security_id, side=side, quantity=quantity, price=price, gross=gross, accrued=accrued, trade_date=db.today, created_by=db.user_id)
    approvals.request(db, "invest.trade", "trade", t["id"], f"{t['reference']} · {side} {quantity} × {s['ticker']} @ {price}", "invest.approve", amount_pln=ledger.to_pln(db, gross + accrued, s["currency"]))
    db.audit("invest.trade_entered", "trade", t["id"], side=side, isin=s["isin"], quantity=quantity, price=price)
    return t


def _reject(db: Db, req: dict, comment):
    db.exec("UPDATE invest.trades SET status='REJECTED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("invest.trade", on_reject=_reject)
def settle_trade(db: Db, req: dict):
    t = db.need("SELECT * FROM invest.trades WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    s = db.need("SELECT * FROM invest.securities WHERE id=%s", (t["security_id"],))
    ccy, asset = s["currency"], gl(db, ASSET_GL[s["kind"]], s["currency"])
    pos = db.one("SELECT * FROM invest.positions WHERE portfolio_id=%s AND security_id=%s FOR UPDATE", (t["portfolio_id"], t["security_id"]))
    pnl = D(0)
    if t["side"] == "BUY":
        entries = [dr(asset, t["gross"], ccy), cr(nostro(db, ccy), t["gross"] + t["accrued"], ccy)] + ([dr(gl(db, "1410", ccy), t["accrued"], ccy)] if t["accrued"] else [])
        db.exec("""INSERT INTO invest.positions AS p (portfolio_id, security_id, quantity, book_value, accrued) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (portfolio_id, security_id)
            DO UPDATE SET quantity=p.quantity+EXCLUDED.quantity, book_value=p.book_value+EXCLUDED.book_value, accrued=p.accrued+EXCLUDED.accrued""", (t["portfolio_id"], t["security_id"], t["quantity"], t["gross"], t["accrued"]))
    else:
        if not pos or pos["quantity"] < t["quantity"]:
            raise DomainError("INSUFFICIENT_POSITION", held=pos["quantity"] if pos else 0)
        share = t["quantity"] / pos["quantity"]
        cost, fva, acc = (rnd(pos[k] * share, ccy) for k in ("book_value", "fair_value_adj", "accrued"))
        pnl = t["gross"] - cost - fva + (t["accrued"] - acc)
        entries = [dr(nostro(db, ccy), t["gross"] + t["accrued"], ccy), cr(asset, cost, ccy)]
        if fva:
            entries.append(cr(gl(db, "1390", ccy), fva, ccy) if fva > 0 else dr(gl(db, "1390", ccy), -fva, ccy))
        if acc:
            entries.append(cr(gl(db, "1410", ccy), acc, ccy))
        if pnl:
            entries += leg(db, "C", "4220", pnl, ccy) if pnl > 0 else leg(db, "D", "4220", -pnl, ccy)
        db.exec("UPDATE invest.positions SET quantity=quantity-%s, book_value=book_value-%s, fair_value_adj=fair_value_adj-%s, accrued=accrued-%s WHERE portfolio_id=%s AND security_id=%s",
                (t["quantity"], cost, fva, acc, t["portfolio_id"], t["security_id"]))
    j = post(db, "SECURITIES", f"{t['reference']} {t['side']} {s['ticker']}", entries, f"trade:{t['id']}", reference=t["reference"])
    db.exec("UPDATE invest.trades SET status='SETTLED', journal_id=%s, realised_pnl=%s WHERE id=%s", (j["id"], pnl, t["id"]))
    db.audit("invest.trade_settled", "trade", t["id"], pnl=pnl)


def accrue(db: Db, until) -> dict:
    """Coupon accrual, coupon receipts and redemptions."""
    out = {"accrued": 0, "coupons": 0, "redeemed": 0}
    for p in db.all("""SELECT p.*, s.kind, s.currency, s.coupon, s.frequency, s.maturity, s.face_value, s.ticker FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id
            WHERE p.quantity > 0 AND s.kind<>'EQUITY' ORDER BY p.portfolio_id, p.security_id FOR UPDATE OF p"""):
        ccy, face, key = p["currency"], p["quantity"] * p["face_value"], (p["portfolio_id"], p["security_id"])
        receivable = rnd(p["accrued"], ccy)
        if p["frequency"] and p["maturity"] > db.today:
            prev, dates = bondmath.coupon_dates(db.today, p["maturity"], p["frequency"])
            last = db.val("SELECT max(business_date) FROM core.eod_runs WHERE step='securities' AND business_date < %s", (db.today,))
            if last and prev > last:  # a coupon fell due since the previous run
                coupon = rnd(face * p["coupon"] / p["frequency"], ccy)
                _receive_coupon(db, p, coupon, receivable, f"coupon:{key[0]}:{key[1]}:{prev}")
                db.exec("UPDATE invest.positions SET accrued=0 WHERE portfolio_id=%s AND security_id=%s", key)
                out["coupons"] += 1
            days = (min(until, dates[0]) - max(db.today, prev)).days
            amount = face * p["coupon"] / p["frequency"] * days / (dates[0] - prev).days
            db.exec("UPDATE invest.positions SET accrued=accrued+%s WHERE portfolio_id=%s AND security_id=%s", (amount, *key))
            ledger.accrue(db, "securities", "1410", "4020", ccy, amount, f"Odsetki {p['ticker']}", f"accr:sec:{key[0]}:{key[1]}:{db.today}")
            out["accrued"] += 1
        elif p["maturity"] <= db.today:
            carrying = p["book_value"] + p["fair_value_adj"]
            entries = [dr(nostro(db, ccy), face, ccy), cr(gl(db, ASSET_GL[p["kind"]], ccy), p["book_value"], ccy)]
            if p["fair_value_adj"]:
                entries.append(cr(gl(db, "1390", ccy), p["fair_value_adj"], ccy) if p["fair_value_adj"] > 0 else dr(gl(db, "1390", ccy), -p["fair_value_adj"], ccy))
            diff = face - carrying
            if diff:
                entries += leg(db, "C", "4220", diff, ccy) if diff > 0 else leg(db, "D", "4220", -diff, ccy)
            post(db, "SECURITIES", f"Wykup {p['ticker']}", entries, f"redeem:{key[0]}:{key[1]}")
            if p["frequency"]:
                _receive_coupon(db, p, rnd(face * p["coupon"] / p["frequency"], ccy), receivable, f"coupon:{key[0]}:{key[1]}:{p['maturity']}")
            db.exec("UPDATE invest.positions SET quantity=0, book_value=0, fair_value_adj=0, accrued=0 WHERE portfolio_id=%s AND security_id=%s", key)
            out["redeemed"] += 1
    return out


def _receive_coupon(db: Db, p: dict, coupon: Decimal, receivable: Decimal, key: str):
    ccy, diff = p["currency"], coupon - receivable
    entries = [dr(nostro(db, ccy), coupon, ccy)] + ([cr(gl(db, "1410", ccy), receivable, ccy)] if receivable else [])
    if diff:
        entries += leg(db, "C", "4020", diff, ccy) if diff > 0 else leg(db, "D", "4020", -diff, ccy)
    post(db, "COUPON", f"Kupon {p['ticker']}", entries, key)


def revalue(db: Db) -> dict:
    """Mark the book to market. Simplification: every portfolio is carried at fair value through profit or loss."""
    total = D(0)
    for p in db.all("""SELECT p.*, s.kind, s.currency, s.face_value, s.frequency, s.coupon, s.maturity, s.ticker FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id
            WHERE p.quantity > 0 AND (s.maturity IS NULL OR s.maturity > %s) ORDER BY 1,2""", (db.today,)):
        market, _ = value(p, p["quantity"], latest_price(db, p["security_id"]), db.today)
        adj = market - p["book_value"]
        diff = adj - p["fair_value_adj"]
        if diff:
            ccy = p["currency"]
            entries = [dr(gl(db, "1390", ccy), diff, ccy), *leg(db, "C", "4220", diff, ccy)] if diff > 0 else [*leg(db, "D", "4220", -diff, ccy), cr(gl(db, "1390", ccy), -diff, ccy)]
            post(db, "REVALUATION", f"Wycena {p['ticker']}", entries, f"mtm:{p['portfolio_id']}:{p['security_id']}:{db.today}")
            db.exec("UPDATE invest.positions SET fair_value_adj=%s WHERE portfolio_id=%s AND security_id=%s", (adj, p["portfolio_id"], p["security_id"]))
        total += diff
    return {"change": total}


def positions(db: Db, portfolio_id: int | None = None) -> list[dict]:
    rows = db.all("""SELECT p.portfolio_id, pf.code AS portfolio, p.quantity, p.book_value, p.accrued, s.*, fx.mid(s.currency, core.business_date()) AS mid FROM invest.positions p JOIN invest.securities s ON s.id=p.security_id
        JOIN invest.portfolios pf ON pf.id=p.portfolio_id WHERE p.quantity > 0 AND (%s::bigint IS NULL OR p.portfolio_id=%s) ORDER BY pf.id, s.kind, s.ticker""", (portfolio_id, portfolio_id))
    for r in rows:
        r["price"] = latest_price(db, r["id"])
        r["market_value"], r["accrued"] = value(r, r["quantity"], r["price"], db.today)
        r["market_value_pln"] = rnd((r["market_value"] + r["accrued"]) * r["mid"])
        r["unrealised"] = r["market_value"] - r["book_value"]
        r.update(analytics(r, r["price"], db.today))
    return rows


def performance(db: Db, portfolio_id: int, days: int = 180) -> dict:
    """Return history of today's holdings, volatility, Sharpe ratio and drawdown; allocation against strategic targets."""
    pos = positions(db, portfolio_id)
    pf = db.need("SELECT * FROM invest.portfolios WHERE id=%s", (portfolio_id,))
    total = sum((p["market_value_pln"] for p in pos), D(0))
    alloc: dict[str, Decimal] = {}
    for p in pos:
        alloc[p["kind"]] = alloc.get(p["kind"], D(0)) + p["market_value_pln"]
    out = {"portfolio": pf, "market_value_pln": total, "unrealised_pln": sum((rnd(p["unrealised"] * p["mid"]) for p in pos), D(0)),
           "allocation": [{"kind": k, "value_pln": alloc.get(k, D(0)), "weight": round(alloc.get(k, D(0)) / total, 4) if total else 0, "target": pf["targets"].get(k, 0)} for k in sorted(set(alloc) | set(pf["targets"]))], "series": []}
    bonds = [p for p in pos if p.get("modified")]
    bv = sum(float(p["market_value_pln"]) for p in bonds)
    if bv:
        out["duration"] = sum(p["modified"] * float(p["market_value_pln"]) for p in bonds) / bv
        out["convexity"] = sum(p["convexity"] * float(p["market_value_pln"]) for p in bonds) / bv
        out["yield"] = sum(p["ytm"] * float(p["market_value_pln"]) for p in bonds) / bv
        out["dv01_pln"] = sum(p["modified"] * float(p["market_value_pln"]) for p in bonds) / 10000
    if not pos:
        return out
    px = pd.DataFrame(db.all("SELECT price_date, security_id, price FROM invest.prices WHERE security_id = ANY(%s) AND price_date BETWEEN %s::date - %s AND %s ORDER BY 1", ([p["id"] for p in pos], db.today, days, db.today)))
    if len(px) == 0:
        return out
    px["price"] = px["price"].astype(float)
    table = px.pivot(index="price_date", columns="security_id", values="price").ffill().dropna()
    weights = pd.Series({p["id"]: float(p["market_value_pln"]) for p in pos}).groupby(level=0).sum()
    carry = pd.Series({p["id"]: float(p["coupon"] or 0) / 252 for p in pos}).groupby(level=0).first()
    ret = ((table.pct_change().dropna() + carry) * (weights / weights.sum())).sum(axis=1)
    if len(ret) > 2:
        idx = (1 + ret).cumprod() * 100
        vol = float(ret.std() * np.sqrt(252))
        annual = float((1 + ret).prod() ** (252 / len(ret)) - 1)
        out.update(volatility=vol, annual_return=annual, sharpe=(annual - 0.04) / vol if vol else None, max_drawdown=float((idx / idx.cummax() - 1).min()), series=[{"date": d, "index": round(float(v), 4)} for d, v in idx.items()])
    return out


# ── bond issuance ──
def create_issuance(db: Db, d: dict) -> dict:
    c = db.need("SELECT kind, kyc_status, display_name FROM crm.customers WHERE id=%s", (d["issuer_id"],))
    if c["kind"] != "COMPANY" or c["kyc_status"] != "VERIFIED":
        raise DomainError("KYC_REQUIRED")
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM invest.issuances")
    i = db.insert("invest.issuances", reference=f"EM{db.today:%Y}/{n:04d}", **d)
    db.audit("issuance.created", "issuance", i["id"], target=d["target"], coupon=d["coupon"])
    return i


def place_order(db: Db, issuance_id: int, account_id: int, amount: Decimal, limit_coupon: Decimal | None) -> dict:
    i = db.need("SELECT * FROM invest.issuances WHERE id=%s FOR UPDATE", (issuance_id,))
    if i["status"] != "BOOKBUILDING":
        raise DomainError("INVALID_STATE", status=i["status"])
    a = db.need("SELECT a.id, a.currency, a.customer_id, c.display_name FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id WHERE a.id=%s AND a.kind='CUSTOMER' AND a.status='ACTIVE'", (account_id,))
    if a["currency"] != i["currency"] or amount % i["face_value"] or a["customer_id"] == i["issuer_id"]:
        raise DomainError("VALIDATION", field="amount", multiple_of=i["face_value"])
    o = db.insert("invest.orders", issuance_id=issuance_id, investor=a["display_name"], account_id=account_id, amount=amount, limit_coupon=limit_coupon)
    db.audit("issuance.order", "issuance", issuance_id, order=o["id"], amount=amount)
    return o


def allocate(db: Db, issuance_id: int) -> dict:
    """Pro-rata allocation in whole bonds to every order whose limit is met; largest remainders receive the rest."""
    i = db.need("SELECT * FROM invest.issuances WHERE id=%s FOR UPDATE", (issuance_id,))
    if i["status"] != "BOOKBUILDING":
        raise DomainError("INVALID_STATE", status=i["status"])
    orders = db.all("SELECT * FROM invest.orders WHERE issuance_id=%s AND (limit_coupon IS NULL OR limit_coupon <= %s) ORDER BY id", (issuance_id, i["coupon"]))
    demand, face = sum((o["amount"] for o in orders), D(0)), i["face_value"]
    if demand < i["target"]:
        raise DomainError("BOOK_NOT_COVERED", demand=demand, target=i["target"])
    units, total = {}, int(i["target"] / face)
    exact = {o["id"]: o["amount"] / demand * total for o in orders}
    for o in orders:
        units[o["id"]] = int(exact[o["id"]].to_integral_value(ROUND_DOWN))
    for oid in sorted(exact, key=lambda k: (units[k] - exact[k], k))[: total - sum(units.values())]:
        units[oid] += 1
    db.many("UPDATE invest.orders SET allocated=%s WHERE id=%s", [(units[o["id"]] * face, o["id"]) for o in orders])
    db.exec("UPDATE invest.issuances SET status='ALLOCATED' WHERE id=%s", (issuance_id,))
    r = approvals.request(db, "invest.issuance", "issuance", issuance_id, f"{i['reference']} · {i['name']} · {i['target']} {i['currency']}", "invest.approve", amount_pln=ledger.to_pln(db, i["target"], i["currency"]))
    db.audit("issuance.allocated", "issuance", issuance_id, demand=demand, orders=len(orders))
    return {"demand": demand, "cover": round(demand / i["target"], 2), "approval_id": r["id"]}


def _reject_issue(db: Db, req: dict, comment):
    db.exec("UPDATE invest.issuances SET status='WITHDRAWN' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("invest.issuance", on_reject=_reject_issue)
def _settle_issue(db: Db, req: dict):
    """Delivery versus payment: investors pay, the issuer receives the proceeds less the arrangement fee."""
    i = db.need("SELECT * FROM invest.issuances WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    issuer = db.one("SELECT id FROM core.accounts WHERE customer_id=%s AND kind='CUSTOMER' AND currency=%s AND status='ACTIVE' AND matures_on IS NULL ORDER BY id LIMIT 1", (i["issuer_id"], i["currency"]))
    if not issuer:
        raise DomainError("ACCOUNT_NOT_FOUND")
    fee = rnd(i["target"] * i["fee_pct"], i["currency"])
    entries = [dr(o["account_id"], o["allocated"], i["currency"]) for o in db.all("SELECT * FROM invest.orders WHERE issuance_id=%s AND allocated > 0 ORDER BY id", (i["id"],))]
    entries += [cr(issuer["id"], i["target"], i["currency"]), dr(issuer["id"], fee, i["currency"]), *leg(db, "C", "4140", fee, i["currency"])]
    j = post(db, "BOND_ISSUE", f"Emisja {i['name']}", entries, f"issue:{i['id']}", reference=i["reference"])
    body = f"PLBPS{i['id']:06d}"
    company = db.one("SELECT industry FROM crm.companies WHERE customer_id=%s", (i["issuer_id"],))
    issuer_name = db.val("SELECT display_name FROM crm.customers WHERE id=%s", (i["issuer_id"],))
    s = db.insert("invest.securities", isin=body + isin_check_digit(body), ticker=f"BPE{i['id']:03d}", name=i["name"], kind="CORPORATE_BOND", issuer=issuer_name, country="PL", currency=i["currency"], sector=company["industry"],
                  risk_weight=1, face_value=i["face_value"], coupon=i["coupon"], frequency=2, issue_date=db.today, maturity=add_months(db.today, 12 * i["term_years"]))
    db.insert("invest.prices", security_id=s["id"], price_date=db.today, price=D(100))
    db.exec("UPDATE invest.issuances SET status='SETTLED', security_id=%s, journal_id=%s WHERE id=%s", (s["id"], j["id"], i["id"]))
    db.audit("issuance.settled", "issuance", i["id"], isin=s["isin"], fee=fee)

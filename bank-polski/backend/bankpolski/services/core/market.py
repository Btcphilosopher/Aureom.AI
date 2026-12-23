"""Simulated interest-rate indices, yield curves and security prices. Deterministic per date; never used in production."""
import math
import random
from decimal import Decimal

from ...shared.config import settings
from ...shared.db import Db
from ..investments import bondmath

INDEX_BASE = {"WIBOR3M": 0.0412, "WIBOR6M": 0.0405, "POLSTR": 0.0388, "EURIBOR3M": 0.0204}
TENORS = [1, 7, 30, 90, 180, 365, 730, 1095, 1825, 2555, 3650, 7300]
CURVES = {  # short rate, long rate, speed
    "PLN_SWAP": (0.0390, 0.0440, 900), "PLN_GOV": (0.0385, 0.0515, 1500), "EUR_SWAP": (0.0195, 0.0265, 1600), "USD_SWAP": (0.0370, 0.0365, 1200)}
SPREAD = {"AAA": 0.0005, "AA": 0.0015, "A": 0.0040, "BBB": 0.0110, "BB": 0.0240, "B": 0.0400}


def _level(name: str, on) -> float:
    """Slow, smooth deviation of a curve from its base: two sine waves and a little daily noise, all derived from the date."""
    t = on.toordinal()
    phase = random.Random(name).random() * 6.283
    return 0.0022 * math.sin(t / 95 + phase) + 0.0011 * math.sin(t / 23 + 2 * phase) + random.Random(f"{name}:{on}").gauss(0, 0.00025)


def curve(name: str, on) -> dict[int, float]:
    short, long, speed = CURVES[name]
    shift = _level(name, on)
    return {d: short + (long - short) * (1 - math.exp(-d / speed)) + shift for d in TENORS}


def _interp(points: dict[int, float], days: int) -> float:
    ts = sorted(points)
    if days <= ts[0]:
        return points[ts[0]]
    for a, b in zip(ts, ts[1:], strict=False):
        if days <= b:
            return points[a] + (points[b] - points[a]) * (days - a) / (b - a)
    return points[ts[-1]]


def security_price(s: dict, on, previous: float | None) -> float | None:
    if s["kind"] == "EQUITY":
        rng = random.Random(f"{s['isin']}:{on}")
        market = random.Random(f"wig:{on}").gauss(0, 1)
        base = previous or 20 + random.Random(s["isin"]).random() * 160
        return base * math.exp(0.0002 + 0.011 * (0.6 * market + 0.8 * rng.gauss(0, 1)))
    if s["maturity"] <= on or (s["issue_date"] and s["issue_date"] > on):
        return None
    name = "PLN_GOV" if s["currency"] == "PLN" else f"{s['currency']}_SWAP" if f"{s['currency']}_SWAP" in CURVES else "EUR_SWAP"
    rating = (s["rating"] or "BBB").rstrip("+-")
    credit = 0 if s["kind"] in ("GOVERNMENT_BOND", "TREASURY_BILL") and s["currency"] == "PLN" else SPREAD.get(rating, 0.015)
    y = _interp(curve(name, on), (s["maturity"] - on).days) + credit + 0.4 * _level("spread:" + s["issuer"], on)
    return bondmath.price(on, s["maturity"], float(s["coupon"]), s["frequency"], y)["clean"]


def simulate(db: Db, on) -> dict:
    if settings().market_data != "simulated":
        return {"source": "external"}  # licensed feeds write these tables in production
    db.many("INSERT INTO lending.index_rates(code, rate_date, rate) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            [(c, on, Decimal(f"{base + _level('PLN_SWAP' if c != 'EURIBOR3M' else 'EUR_SWAP', on):.4f}")) for c, base in INDEX_BASE.items()])
    db.many("INSERT INTO treasury.curves(curve, curve_date, tenor_days, rate) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            [(name, on, d, Decimal(f"{r:.6f}")) for name in CURVES for d, r in curve(name, on).items()])
    rows = []
    for s in db.all("""SELECT s.*, (SELECT price FROM invest.prices p WHERE p.security_id=s.id AND price_date < %s ORDER BY price_date DESC LIMIT 1) AS previous FROM invest.securities s""", (on,)):
        p = security_price(s, on, float(s["previous"]) if s["previous"] else None)
        if p:
            rows.append((s["id"], on, Decimal(f"{p:.6f}")))
    db.many("INSERT INTO invest.prices(security_id, price_date, price) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", rows)
    return {"source": "SIMULATED", "prices": len(rows)}

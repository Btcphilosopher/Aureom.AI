"""Bond pricing engine: clean and dirty price, accrued interest, yield to maturity, duration, convexity. Prices are % of face."""
from datetime import date

from ...shared.calendar import add_months


def coupon_dates(settle: date, maturity: date, frequency: int) -> tuple[date, list[date]]:
    """Previous coupon date and all future payment dates. Dates run backwards from maturity."""
    if frequency == 0:
        return settle, [maturity]
    step, n, dates = 12 // frequency, 0, []
    while True:
        d = add_months(maturity, -step * n)
        if d <= settle:
            return d, dates[::-1]
        dates.append(d)
        n += 1


def cash_flows(settle: date, maturity: date, coupon: float, frequency: int) -> tuple[float, list[tuple[float, float]]]:
    """Accrued interest and (time in coupon periods or years, amount per 100) pairs. Actual/actual within the coupon period."""
    if maturity <= settle:
        raise ValueError("bond has matured")
    if frequency == 0:
        return 0.0, [((maturity - settle).days / 365, 100.0)]
    prev, dates = coupon_dates(settle, maturity, frequency)
    period = (dates[0] - prev).days
    w = (dates[0] - settle).days / period
    c = coupon * 100 / frequency
    return c * (1 - w), [(w + i, c + (100 if i == len(dates) - 1 else 0)) for i in range(len(dates))]


def dirty_price(settle, maturity, coupon, frequency, ytm) -> float:
    _, flows = cash_flows(settle, maturity, coupon, frequency)
    m = frequency or 1
    return sum(cf / (1 + ytm / m) ** t for t, cf in flows)


def price(settle: date, maturity: date, coupon: float, frequency: int, ytm: float) -> dict:
    accrued, flows = cash_flows(settle, maturity, coupon, frequency)
    m = frequency or 1
    y = ytm / m
    pv = [(t, cf / (1 + y) ** t) for t, cf in flows]
    dirty = sum(v for _, v in pv)
    macaulay = sum(t * v for t, v in pv) / dirty / m
    convexity = sum(t * (t + 1) * v for t, v in pv) / (dirty * (1 + y) ** 2 * m ** 2)
    modified = macaulay / (1 + y)
    return {"clean": dirty - accrued, "dirty": dirty, "accrued": accrued, "ytm": ytm, "macaulay": macaulay, "modified": modified, "convexity": convexity, "dv01": modified * dirty / 10000,
            "flows": [{"period": t, "amount": cf, "pv": v} for (t, cf), (_, v) in zip(flows, pv, strict=True)]}


def yield_to_maturity(settle: date, maturity: date, coupon: float, frequency: int, clean: float) -> float:
    """Bisection on a monotone function: always converges."""
    accrued, _ = cash_flows(settle, maturity, coupon, frequency)
    target, lo, hi = clean + accrued, -0.5, 5.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if dirty_price(settle, maturity, coupon, frequency, mid) > target:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12:
            break
    return (lo + hi) / 2

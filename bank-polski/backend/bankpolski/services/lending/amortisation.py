"""Loan mathematics. Pure functions on Decimal; no database."""
from datetime import date
from decimal import Decimal

from ...shared.calendar import add_months
from ...shared.money import rnd

ONE = Decimal(1)
STRESS_BUFFER = Decimal("0.025")  # KNF Recommendation S: interest-rate buffer used in affordability tests


def annuity(principal: Decimal, annual_rate: Decimal, months: int, currency="PLN") -> Decimal:
    if months <= 0:
        return rnd(principal, currency)
    r = annual_rate / 12
    return rnd(principal / months if r == 0 else principal * r / (ONE - (ONE + r) ** -months), currency)


def schedule(principal: Decimal, annual_rate: Decimal, months: int, kind: str = "ANNUITY", start: date | None = None, grace: int = 0, currency: str = "PLN") -> list[dict]:
    """Monthly schedule (30/360). The last instalment absorbs rounding, so principal always sums exactly to the loan amount.

    ANNUITY     raty równe      - equal instalments
    DECREASING  raty malejące   - equal principal, falling interest
    BULLET      - interest monthly, principal at maturity
    During `grace` months only interest is paid.
    """
    start = start or date.today()
    r, rows, opening = annual_rate / 12, [], Decimal(principal)
    paying = months - grace
    level = annuity(opening, annual_rate, paying, currency) if kind == "ANNUITY" else None
    slice_ = rnd(opening / paying, currency) if kind == "DECREASING" else None
    for n in range(1, months + 1):
        interest = rnd(opening * r, currency)
        if n == months:
            part = opening
        elif n <= grace or kind == "BULLET":
            part = Decimal(0)
        elif kind == "ANNUITY":
            part = min(max(level - interest, Decimal(0)), opening)
        else:
            part = min(slice_, opening)
        rows.append({"no": n, "period_from": add_months(start, n - 1), "due_date": add_months(start, n), "opening": opening, "principal": part, "interest": interest,
                     "total": part + interest, "closing": opening - part})
        opening -= part
    return rows


def summary(rows: list[dict]) -> dict:
    interest = sum(x["interest"] for x in rows)
    return {"first_instalment": rows[0]["total"], "last_instalment": rows[-1]["total"], "highest_instalment": max(x["total"] for x in rows), "total_interest": interest,
            "total_paid": interest + sum(x["principal"] for x in rows)}


def mortgage(property_value: Decimal, down_payment: Decimal, years: int, base_rate: Decimal, margin: Decimal, kind: str, start: date, monthly_income: Decimal | None = None,
             monthly_obligations: Decimal = Decimal(0)) -> dict:
    """Calculator with rate scenarios and the regulatory affordability view."""
    principal = property_value - down_payment
    months, rate = years * 12, base_rate + margin
    rows = schedule(principal, rate, months, kind, start)
    scenarios = []
    for bp in (-200, -100, 0, 100, 200, 300, 400):
        r = max(rate + Decimal(bp) / 10000, Decimal(0))
        scenarios.append({"shift_bp": bp, "rate": r, **summary(schedule(principal, r, months, kind, start))})
    out = {"principal": principal, "rate": rate, "ltv": (principal / property_value).quantize(Decimal("0.0001")), "months": months, "schedule": rows, "summary": summary(rows), "scenarios": scenarios}
    if monthly_income:
        stressed = summary(schedule(principal, rate + STRESS_BUFFER, months, kind, start))["highest_instalment"]
        out["dsti"] = ((rows[0]["total"] + monthly_obligations) / monthly_income).quantize(Decimal("0.0001"))
        out["dsti_stressed"] = ((stressed + monthly_obligations) / monthly_income).quantize(Decimal("0.0001"))
    return out


def apr(principal: Decimal, fee: Decimal, rows: list[dict]) -> Decimal:
    """RRSO (annual percentage rate of charge, Directive 2008/48/EC): the rate that equates the net payout with the instalments."""
    net, flows = float(principal - fee), [(x["no"] / 12, float(x["total"])) for x in rows]
    lo, hi = 0.0, 10.0
    for _ in range(100):
        m = (lo + hi) / 2
        if sum(v / (1 + m) ** t for t, v in flows) > net:
            lo = m
        else:
            hi = m
    return Decimal(str(round((lo + hi) / 2, 6)))

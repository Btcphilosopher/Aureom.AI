"""Credit assessment. Produces a score, an explanation and a recommendation - never a decision."""
import hashlib
import math
from decimal import Decimal
from typing import Protocol

from ...shared import ledger
from ...shared.config import settings
from ...shared.db import Db
from ...shared.errors import DomainError
from . import amortisation

MODEL_VERSION = "BP-SCORE 1.0"
D = Decimal


class CreditBureau(Protocol):
    def history(self, customer: dict) -> dict: ...


class SimulatedBureau:
    """Stands in for BIK (Biuro Informacji Kredytowej). Deterministic per customer."""
    def history(self, customer):
        h = int(hashlib.sha256(f"bik:{customer['number']}".encode()).hexdigest(), 16)
        late = 0 if h % 100 < 82 else (1 if h % 100 < 94 else 3)
        return {"source": "SIMULATED", "score": 95 - (h // 100) % 30 - late * 12, "late_payments_24m": late}


_bureau: CreditBureau | None = None


def register_bureau(bureau: CreditBureau):
    """Called by a module named in BP_EXTENSIONS with a connection to a real bureau."""
    global _bureau
    _bureau = bureau


def bureau() -> CreditBureau:
    if _bureau is None and settings().is_production:
        raise DomainError("BUREAU_NOT_CONFIGURED")   # a credit decision never rests on invented history
    return _bureau or SimulatedBureau()


def band(value, *steps):
    """Points of the first step whose upper bound is not exceeded; steps are (upper bound, points)."""
    return next(points for bound, points in steps if bound is None or value <= bound)


def pd_from_score(score: int) -> Decimal:
    return D(str(round(min(max(1 / (1 + math.exp((score - 380) / 70)), 0.0003), 0.999), 6)))


def rating(pd: Decimal) -> str:
    return next(r for bound, r in ((D("0.002"), "A"), (D("0.005"), "BBB"), (D("0.015"), "BB"), (D("0.05"), "B"), (D("0.15"), "CCC"), (D(2), "D")) if pd <= bound)


def assess(db: Db, app: dict) -> dict:
    customer = db.need("SELECT * FROM crm.customers WHERE id=%s", (app["customer_id"],))
    product = db.need("SELECT * FROM lending.products WHERE code=%s", (app["product_code"],))
    history = bureau().history(customer)
    base = db.val("SELECT rate FROM lending.index_rates WHERE code=%s ORDER BY rate_date DESC LIMIT 1", (product["base_index"],)) if product["base_index"] else D(0)
    rate = (base or D(0)) + product["margin"]
    factors, breaches = [], []
    metrics = {"rate": rate, "bureau": history}

    def factor(code, value, points):
        factors.append({"code": code, "value": value, "points": points})

    def require(code, ok, value, limit):
        if not ok:
            breaches.append({"code": code, "value": value, "limit": limit})

    internal_dpd = db.val("SELECT COALESCE(max(days_past_due),0) FROM lending.loans WHERE customer_id=%s", (customer["id"],))
    factor("BUREAU_SCORE", history["score"], band(history["score"], (45, -120), (60, -40), (75, 20), (None, 80)))
    factor("LATE_PAYMENTS", history["late_payments_24m"], band(history["late_payments_24m"], (0, 40), (1, -30), (None, -120)))
    if internal_dpd:
        factor("INTERNAL_ARREARS", internal_dpd, band(internal_dpd, (30, -60), (None, -250)))
        require("INTERNAL_ARREARS", internal_dpd <= 30, internal_dpd, 30)
    tenure = (db.today - customer["created_at"].date()).days
    factor("RELATIONSHIP_DAYS", tenure, band(tenure, (90, 0), (730, 10), (None, 25)))

    instalment = amortisation.summary(amortisation.schedule(app["amount"], rate, app["term_months"], app["repayment_type"], db.today, app["grace_months"]))["highest_instalment"] \
        if app["repayment_type"] != "BULLET" and not product["revolving"] else app["amount"] * rate / 12
    if product["segment"] != "CORPORATE":
        income = app["monthly_income"]
        dsti = (instalment + app["monthly_obligations"]) / income if income else D(9)
        stressed_instalment = amortisation.annuity(app["amount"], rate + amortisation.STRESS_BUFFER, app["term_months"])
        stressed = (stressed_instalment + app["monthly_obligations"]) / income if income else D(9)
        dti = (app["amount"] + D(12) * app["monthly_obligations"]) / (income * 12) if income else D(99)
        metrics.update(instalment=instalment, dsti=round(dsti, 4), dsti_stressed=round(stressed, 4), dti=round(dti, 4))
        factor("DSTI", round(dsti, 4), band(dsti, (D("0.25"), 130), (D("0.35"), 80), (D("0.45"), 20), (D("0.50"), -40), (None, -200)))
        factor("INCOME", income, band(income, (5000, -20), (9000, 20), (15000, 45), (None, 60)))
        require("DSTI_MAX", dsti <= D("0.50"), round(dsti, 4), "0.50")
        if product["segment"] == "MORTGAGE":
            require("DSTI_STRESSED_MAX", stressed <= D("0.55"), round(stressed, 4), "0.55")
    else:
        fs = db.one("SELECT * FROM crm.financial_statements WHERE customer_id=%s ORDER BY fiscal_year DESC LIMIT 1", (customer["id"],))
        cash_flow = app["annual_cash_flow"] or (fs["ebitda"] if fs else D(0))
        service = app["annual_debt_service"] + instalment * 12
        dscr = cash_flow / service if service else D(99)
        leverage = ((fs["total_debt"] if fs else D(0)) + app["amount"]) / cash_flow if cash_flow > 0 else D(99)
        equity = fs["equity"] / fs["total_assets"] if fs and fs["total_assets"] else D(0)
        metrics.update(instalment=instalment, dscr=round(dscr, 3), leverage=round(leverage, 2), equity_ratio=round(equity, 4))
        factor("DSCR", round(dscr, 3), band(dscr, (D(1), -200), (D("1.2"), -60), (D("1.5"), 30), (D("2.5"), 90), (None, 130)))
        factor("DEBT_TO_EBITDA", round(leverage, 2), band(leverage, (D(2), 70), (D("3.5"), 30), (D(5), -20), (None, -100)))
        factor("EQUITY_RATIO", round(equity, 4), band(equity, (D("0.1"), -80), (D("0.25"), 0), (D("0.4"), 35), (None, 60)))
        require("DSCR_MIN", dscr >= D("1.20"), round(dscr, 3), "1.20")
        require("FINANCIALS_MISSING", fs is not None or app["annual_cash_flow"] > 0, None, None)

    if app["collateral_value"]:
        ltv = app["amount"] / app["collateral_value"]
        metrics["ltv"] = round(ltv, 4)
        factor("LTV", round(ltv, 4), band(ltv, (D("0.5"), 60), (D("0.7"), 30), (D("0.8"), 0), (D("0.9"), -50), (None, -120)))
        if product["max_ltv"]:
            require("LTV_MAX", ltv <= product["max_ltv"], round(ltv, 4), product["max_ltv"])
    elif product["secured"]:
        require("COLLATERAL_MISSING", False, None, None)

    own_funds = db.val("SELECT COALESCE(sum(b.credit_total-b.debit_total),0) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code IN ('3010','3020','3030')")
    exposure = db.val("""SELECT COALESCE(sum(b.balance * fx.mid(a.currency, core.business_date())),0) FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id
        WHERE a.kind='LOAN' AND a.customer_id=%s""", (customer["id"],)) + ledger.to_pln(db, app["amount"], app["currency"])
    metrics.update(exposure_after=round(exposure, 2), exposure_to_own_funds=round(exposure / own_funds, 4) if own_funds else None)
    if own_funds:
        require("LARGE_EXPOSURE", exposure <= own_funds * D("0.25"), round(exposure / own_funds, 4), "0.25")

    score = max(0, min(1000, 500 + sum(f["points"] for f in factors)))
    pd = pd_from_score(score)
    if len(breaches) >= 2 or pd > D("0.15"):
        recommendation = "DECLINE"
    elif breaches or pd > D("0.05"):
        recommendation = "REFER"
    else:
        recommendation = "APPROVE"
    return {"model_version": MODEL_VERSION, "score": score, "rating": rating(pd), "pd": pd, "metrics": metrics, "factors": factors, "breaches": breaches, "recommendation": recommendation}

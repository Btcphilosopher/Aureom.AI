"""Credit applications, human decisions, disbursement, servicing, arrears and provisioning."""
from datetime import date, timedelta
from decimal import Decimal

from ...shared import approvals, ledger
from ...shared.calendar import add_months
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import cr, dr, gl, leg, post
from ...shared.money import rnd
from ..compliance.service import require_verified
from . import amortisation, assessment

D = Decimal


def index_rate(db: Db, code: str | None) -> Decimal:
    if not code:
        return D(0)
    r = db.val("SELECT rate FROM lending.index_rates WHERE code=%s AND rate_date <= %s ORDER BY rate_date DESC LIMIT 1", (code, db.today))
    if r is None:
        raise DomainError("RATE_UNAVAILABLE", index=code)
    return r


def apply(db: Db, d: dict) -> dict:
    require_verified(db, d["customer_id"])
    p = db.need("SELECT * FROM lending.products WHERE code=%s", (d["product_code"],))
    c = db.need("SELECT kind FROM crm.customers WHERE id=%s", (d["customer_id"],))
    if (c["kind"] == "COMPANY") != (p["segment"] == "CORPORATE"):
        raise DomainError("PRODUCT_NOT_AVAILABLE")
    if d["amount"] > p["max_amount"] or d["term_months"] > p["max_term"] or d.get("grace_months", 0) >= d["term_months"]:
        raise DomainError("PRODUCT_LIMIT", max_amount=p["max_amount"], max_term=p["max_term"])
    if p["secured"] and not (d.get("collateral_value") and d.get("collateral_type")):
        raise DomainError("COLLATERAL_REQUIRED")
    a = db.need("SELECT currency, status, matures_on FROM core.accounts WHERE id=%s AND customer_id=%s AND kind='CUSTOMER'", (d["settlement_account_id"], d["customer_id"]))
    if a["currency"] != d.get("currency", "PLN") or a["status"] != "ACTIVE" or a["matures_on"]:
        raise DomainError("CURRENCY_MISMATCH")
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM lending.applications")
    app = db.insert("lending.applications", reference=f"W{db.today:%Y}/{n:06d}", created_by=db.user_id, **d)
    db.audit("loan.applied", "application", app["id"], product=d["product_code"], amount=d["amount"])
    db.emit("loan.applied", app["id"], product=d["product_code"])
    return app


def assess(db: Db, application_id: int) -> dict:
    app = db.need("SELECT * FROM lending.applications WHERE id=%s FOR UPDATE", (application_id,))
    if app["status"] not in ("SUBMITTED", "ASSESSED"):
        raise DomainError("INVALID_STATE", status=app["status"])
    r = db.insert("lending.assessments", application_id=application_id, created_by=db.user_id, **assessment.assess(db, app))
    db.exec("UPDATE lending.applications SET status='ASSESSED' WHERE id=%s", (application_id,))
    db.audit("loan.assessed", "application", application_id, score=r["score"], pd=r["pd"], recommendation=r["recommendation"], model=r["model_version"])
    return r


def submit_for_decision(db: Db, application_id: int) -> dict:
    app = db.need("SELECT a.*, c.display_name FROM lending.applications a JOIN crm.customers c ON c.id=a.customer_id WHERE a.id=%s FOR UPDATE OF a", (application_id,))
    if app["status"] != "ASSESSED":
        raise DomainError("NOT_ASSESSED", status=app["status"])
    s = db.one("SELECT * FROM lending.assessments WHERE application_id=%s ORDER BY id DESC LIMIT 1", (application_id,))
    amount_pln = ledger.to_pln(db, app["amount"], app["currency"])
    # One more pair of eyes when the model does not recommend approval.
    required = approvals.tiers(amount_pln, (0, 1), (1_000_000, 2)) + (s["recommendation"] != "APPROVE")
    db.exec("UPDATE lending.applications SET status='IN_APPROVAL' WHERE id=%s", (application_id,))
    return approvals.request(db, "lending.decision", "application", application_id, f"{app['reference']} · {app['display_name']} · {app['product_code']} · {app['amount']} {app['currency']}",
                             "lending.approve", amount_pln=amount_pln, required=required, payload={"score": s["score"], "rating": s["rating"], "recommendation": s["recommendation"], "breaches": s["breaches"]})


def _decline(db: Db, req: dict, comment):
    db.exec("UPDATE lending.applications SET status='DECLINED', decision_reason=%s WHERE id=%s", (comment, int(req["entity_id"])))
    db.audit("loan.declined", "application", req["entity_id"], reason=comment)


@approvals.operation("lending.decision", on_reject=_decline)
def _approve(db: Db, req: dict):
    db.exec("UPDATE lending.applications SET status='APPROVED' WHERE id=%s", (int(req["entity_id"]),))
    db.audit("loan.approved", "application", req["entity_id"], request=req["id"])


def disburse(db: Db, application_id: int) -> dict:
    app = db.need("SELECT * FROM lending.applications WHERE id=%s FOR UPDATE", (application_id,))
    if app["status"] != "APPROVED":
        raise DomainError("INVALID_STATE", status=app["status"])
    require_verified(db, app["customer_id"])
    p = db.need("SELECT * FROM lending.products WHERE code=%s", (app["product_code"],))
    s = db.need("SELECT pd FROM lending.assessments WHERE application_id=%s ORDER BY id DESC LIMIT 1", (application_id,))
    c = db.need("SELECT branch_id FROM crm.customers WHERE id=%s", (app["customer_id"],))
    base = index_rate(db, p["base_index"])
    rate = base + p["margin"]
    number = f"KR{db.val('SELECT nextval(%s)', ('core.account_number_seq',)):010d}"
    acc = db.insert("core.accounts", number=number, kind="LOAN", gl_code=p["gl_code"], currency=app["currency"], normal_side="D", customer_id=app["customer_id"], branch_id=c["branch_id"],
                    name=p["name_pl"], credit_limit=app["amount"], opened_on=db.today, created_by=db.user_id)
    loan = db.insert("lending.loans", number=number, application_id=application_id, customer_id=app["customer_id"], account_id=acc["id"], settlement_account_id=app["settlement_account_id"],
                     product_code=p["code"], principal=app["amount"], currency=app["currency"], base_index=p["base_index"], base_rate=base, margin=p["margin"], annual_rate=rate,
                     term_months=app["term_months"], repayment_type=app["repayment_type"], start_date=db.today, maturity_date=add_months(db.today, app["term_months"]),
                     collateral_type=app["collateral_type"], collateral_value=app["collateral_value"], collateral_ref=app["collateral_ref"], origination_pd=s["pd"], current_pd=s["pd"])
    fee = rnd(app["amount"] * p["origination_fee"], app["currency"])
    if p["revolving"]:
        commitment(db, loan, app["amount"], f"limit:{loan['id']}")
        entries = []
    else:
        rows = amortisation.schedule(app["amount"], rate, app["term_months"], app["repayment_type"], db.today, app["grace_months"], app["currency"])
        db.many("INSERT INTO lending.schedule(loan_id, no, period_from, due_date, opening, principal, interest, closing) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                [(loan["id"], r["no"], r["period_from"], r["due_date"], r["opening"], r["principal"], r["interest"], r["closing"]) for r in rows])
        entries = [dr(acc["id"], app["amount"], app["currency"]), cr(app["settlement_account_id"], app["amount"], app["currency"])]
    if fee:
        entries += [dr(app["settlement_account_id"], fee, app["currency"]), *leg(db, "C", "4130", fee, app["currency"])]
    if entries:
        post(db, "LOAN_DISBURSEMENT", f"Uruchomienie kredytu {number}", entries, f"loan:{loan['id']}:disburse", reference=number)
    db.exec("UPDATE lending.applications SET status='DISBURSED' WHERE id=%s", (application_id,))
    db.audit("loan.disbursed", "loan", loan["id"], number=number, amount=app["amount"], rate=rate)
    db.emit("loan.disbursed", loan["id"], number=number)
    return loan


def commitment(db: Db, loan: dict, change: Decimal, key: str):
    """Off-balance-sheet undrawn commitment of a revolving facility."""
    if change:
        a, b = gl(db, "9030", loan["currency"]), gl(db, "9090", loan["currency"])
        post(db, "COMMITMENT", f"Zobowiązanie warunkowe {loan['number']}", [dr(a if change > 0 else b, abs(change), loan["currency"]), cr(b if change > 0 else a, abs(change), loan["currency"])], key)


def draw(db: Db, loan_id: int, amount: Decimal, key: str) -> dict:
    loan = db.need("SELECT l.*, p.revolving FROM lending.loans l JOIN lending.products p ON p.code=l.product_code WHERE l.id=%s FOR UPDATE OF l", (loan_id,))
    if not loan["revolving"] or loan["status"] != "ACTIVE" or loan["days_past_due"] > 0 or loan["maturity_date"] <= db.today:
        raise DomainError("INVALID_STATE", status=loan["status"])
    j = post(db, "LOAN_DRAWDOWN", f"Wypłata z linii {loan['number']}", [dr(loan["account_id"], amount, loan["currency"]), cr(loan["settlement_account_id"], amount, loan["currency"])], key, reference=loan["number"])
    commitment(db, loan, -amount, f"draw:{j['id']}")
    db.audit("loan.drawn", "loan", loan_id, amount=amount)
    return j


def rebuild_schedule(db: Db, loan: dict, outstanding: Decimal, rate: Decimal):
    """Recalculate the instalments still ahead after a rate change or an early repayment. The number of instalments stays the same."""
    ahead = db.all("SELECT * FROM lending.schedule WHERE loan_id=%s AND due_date > %s AND status='DUE' ORDER BY no", (loan["id"], db.today))
    overdue = db.val("SELECT COALESCE(sum(principal-paid_principal),0) FROM lending.schedule WHERE loan_id=%s AND due_date <= %s", (loan["id"], db.today))
    if not ahead:
        return
    rows = amortisation.schedule(outstanding - overdue, rate, len(ahead), loan["repayment_type"], ahead[0]["period_from"], 0, loan["currency"])
    first = ahead[0]
    left = (first["due_date"] - db.today).days
    if first["period_from"] < db.today:  # part of the running period has already accrued on the old terms
        days = (first["due_date"] - first["period_from"]).days
        rows[0]["interest"] = rnd(loan["interest_accrued"] + rows[0]["opening"] * rate / 12 * left / days, loan["currency"])
    db.many("UPDATE lending.schedule SET opening=%s, principal=%s, interest=%s, closing=%s WHERE loan_id=%s AND no=%s",
            [(n["opening"], n["principal"], n["interest"], n["closing"], loan["id"], o["no"]) for n, o in zip(rows, ahead, strict=True)])


def prepay(db: Db, loan_id: int, amount: Decimal | None, key: str) -> dict:
    """Early repayment, partial (instalments fall) or full (`amount` omitted)."""
    loan = db.need("SELECT l.*, p.revolving FROM lending.loans l JOIN lending.products p ON p.code=l.product_code WHERE l.id=%s FOR UPDATE OF l", (loan_id,))
    if loan["status"] != "ACTIVE" or loan["days_past_due"] > 0:
        raise DomainError("INVALID_STATE", status=loan["status"], days_past_due=loan["days_past_due"])
    ccy, outstanding = loan["currency"], ledger.balance(db, loan["account_id"])["balance"]
    part = outstanding if amount is None else amount
    if part > outstanding or not part:
        raise DomainError("LOAN_OVERPAYMENT", outstanding=outstanding)
    full = part == outstanding and not loan["revolving"]
    interest = rnd(loan["interest_accrued"], ccy) if full else D(0)
    entries = [dr(loan["settlement_account_id"], part + interest, ccy), cr(loan["account_id"], part, ccy)]
    if interest:
        entries.append(cr(gl(db, "1410", ccy), interest, ccy))
    j = post(db, "LOAN_PREPAYMENT", f"Wcześniejsza spłata {loan['number']}", entries, key, reference=loan["number"])
    if loan["revolving"]:
        commitment(db, loan, part, f"repay:{j['id']}")
    elif full:
        db.exec("UPDATE lending.schedule SET opening=0, principal=0, interest=0, closing=0, paid_principal=0, paid_interest=0, status='PAID', paid_on=%s WHERE loan_id=%s AND status<>'PAID'", (db.today, loan_id))
        _finish(db, loan)
    else:
        rebuild_schedule(db, loan, outstanding - part, loan["annual_rate"])
    db.audit("loan.prepaid", "loan", loan_id, amount=part, interest=interest, full=full)
    return {"principal": part, "interest": interest, "full": full, "txn_id": j["txn_id"]}


def _finish(db: Db, loan: dict):
    db.exec("UPDATE lending.loans SET status='REPAID', interest_accrued=0, days_past_due=0, stage=1 WHERE id=%s", (loan["id"],))
    db.exec("UPDATE core.accounts SET status='CLOSED', closed_on=%s WHERE id=%s", (db.today, loan["account_id"]))
    db.audit("loan.repaid", "loan", loan["id"], number=loan["number"])


# ── end-of-day steps ──
def accrue_interest(db: Db, until: date) -> dict:
    day, total = db.today, {}
    while day < until:
        for r in db.all("""WITH cur AS (
                SELECT l.id, l.currency, x.base, (s.interest - x.base) / (s.due_date - %(d)s::date) AS amt
                FROM lending.loans l JOIN lending.schedule s ON s.loan_id=l.id AND s.period_from <= %(d)s AND s.due_date > %(d)s
                CROSS JOIN LATERAL (SELECT CASE WHEN s.period_from=%(d)s THEN 0 ELSE l.interest_accrued END AS base) x WHERE l.status='ACTIVE'),
              upd AS (UPDATE lending.loans l SET interest_accrued = cur.base + cur.amt FROM cur WHERE cur.id=l.id)
              SELECT currency, sum(amt) AS amt FROM cur GROUP BY 1
              UNION ALL SELECT l.currency, sum(b.balance * l.annual_rate / 365) FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id
                WHERE l.status='ACTIVE' AND p.revolving AND b.balance > 0 GROUP BY 1""", {"d": day}):
            total[r["currency"]] = total.get(r["currency"], D(0)) + r["amt"]
        db.exec("""UPDATE lending.loans l SET interest_accrued = l.interest_accrued + b.balance * l.annual_rate / 365 FROM core.account_balances b, lending.products p
            WHERE b.account_id=l.account_id AND p.code=l.product_code AND p.revolving AND l.status='ACTIVE' AND b.balance > 0""")
        day += timedelta(1)
    for ccy, amount in total.items():
        ledger.accrue(db, "loans", "1410", "4010", ccy, amount, f"Odsetki naliczone od kredytów {db.today}", f"accr:loan:{ccy}:{db.today}")
    return {"currencies": len(total)}


def collect_due(db: Db) -> dict:
    """Collect instalments from the settlement account: interest first, then principal; partial collection is allowed."""
    out = {"paid": 0, "partial": 0, "missed": 0}
    for s in db.all("""SELECT s.*, l.account_id, l.settlement_account_id, l.currency, l.number FROM lending.schedule s JOIN lending.loans l ON l.id=s.loan_id
            WHERE s.status<>'PAID' AND s.due_date <= %s AND l.status='ACTIVE' ORDER BY s.loan_id, s.no FOR UPDATE OF s""", (db.today,)):
        need_i, need_p = s["interest"] - s["paid_interest"], s["principal"] - s["paid_principal"]
        a = db.need("SELECT b.available, a.block_debit FROM core.account_balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.id=%s", (s["settlement_account_id"],))
        funds = D(0) if a["block_debit"] else max(a["available"], D(0))
        pay_i = min(funds, need_i)
        pay_p = min(funds - pay_i, need_p)
        if pay_i + pay_p > 0:
            entries = [dr(s["settlement_account_id"], pay_i + pay_p, s["currency"])]
            if pay_i:
                entries.append(cr(gl(db, "1410", s["currency"]), pay_i, s["currency"]))
            if pay_p:
                entries.append(cr(s["account_id"], pay_p, s["currency"]))
            post(db, "LOAN_REPAYMENT", f"Rata {s['no']} kredytu {s['number']}", entries, f"inst:{s['loan_id']}:{s['no']}:{db.today}", reference=s["number"])
        done = pay_i == need_i and pay_p == need_p
        status = "PAID" if done else ("PARTIAL" if pay_i + pay_p + s["paid_interest"] + s["paid_principal"] > 0 else "OVERDUE")
        db.exec("UPDATE lending.schedule SET paid_interest=paid_interest+%s, paid_principal=paid_principal+%s, status=%s, paid_on=%s WHERE loan_id=%s AND no=%s",
                (pay_i, pay_p, status, db.today if done else None, s["loan_id"], s["no"]))
        out["paid" if done else ("partial" if pay_i + pay_p else "missed")] += 1
    for loan in db.all("""SELECT l.* FROM lending.loans l WHERE l.status='ACTIVE' AND EXISTS (SELECT 1 FROM lending.schedule s WHERE s.loan_id=l.id)
            AND NOT EXISTS (SELECT 1 FROM lending.schedule s WHERE s.loan_id=l.id AND s.status<>'PAID')"""):
        _finish(db, loan)
    return out


def charge_facilities(db: Db) -> dict:
    """Month-end interest on revolving facilities."""
    n = 0
    for loan in db.all("SELECT l.* FROM lending.loans l JOIN lending.products p ON p.code=l.product_code WHERE p.revolving AND l.status='ACTIVE' AND l.interest_accrued >= 0.01 ORDER BY l.id FOR UPDATE OF l"):
        amount = rnd(loan["interest_accrued"], loan["currency"])
        post(db, "LOAN_REPAYMENT", f"Odsetki od linii {loan['number']}", [dr(loan["settlement_account_id"], amount, loan["currency"]), cr(gl(db, "1410", loan["currency"]), amount, loan["currency"])],
             f"rcf:{loan['id']}:{db.today}", reference=loan["number"], force=True)
        db.exec("UPDATE lending.loans SET interest_accrued = interest_accrued - %s WHERE id=%s", (amount, loan["id"]))
        n += 1
    return {"charged": n}


def reprice(db: Db) -> dict:
    """Quarterly reset of variable-rate loans on their own anniversary."""
    n = 0
    for loan in db.all("""SELECT * FROM lending.loans WHERE status='ACTIVE' AND base_index IS NOT NULL AND start_date < %s AND days_past_due=0 ORDER BY id""", (db.today,)):
        months = (db.today.year - loan["start_date"].year) * 12 + db.today.month - loan["start_date"].month
        reset = add_months(loan["start_date"], months)
        last = db.val("SELECT max(business_date) FROM core.eod_runs WHERE step='reprice' AND business_date < %s", (db.today,)) or db.today - timedelta(1)
        if months == 0 or months % 3 or not last < reset <= db.today:
            continue
        base = index_rate(db, loan["base_index"])
        if base == loan["base_rate"]:
            continue
        db.exec("UPDATE lending.loans SET base_rate=%s, annual_rate=%s WHERE id=%s", (base, base + loan["margin"], loan["id"]))
        rebuild_schedule(db, loan, ledger.balance(db, loan["account_id"])["balance"], base + loan["margin"])
        db.audit("loan.repriced", "loan", loan["id"], before=loan["annual_rate"], after=base + loan["margin"])
        n += 1
    return {"repriced": n}


def update_arrears(db: Db) -> dict:
    db.exec("""UPDATE lending.loans l SET days_past_due = x.dpd, stage = CASE WHEN x.dpd >= 90 THEN 3 WHEN x.dpd > 30 OR x.pd > GREATEST(l.origination_pd * 3, 0.02) THEN 2 ELSE 1 END, current_pd = x.pd
        FROM (SELECT l2.id, d.dpd, LEAST(CASE WHEN d.dpd >= 90 THEN 1 WHEN d.dpd > 60 THEN GREATEST(l2.origination_pd * 8, 0.35) WHEN d.dpd > 30 THEN GREATEST(l2.origination_pd * 4, 0.15)
                       WHEN d.dpd > 0 THEN GREATEST(l2.origination_pd * 1.5, 0.02) ELSE l2.origination_pd END, 1) AS pd
              FROM lending.loans l2 CROSS JOIN LATERAL (SELECT GREATEST(COALESCE(%s - min(due_date), 0), 0) AS dpd FROM lending.schedule s WHERE s.loan_id=l2.id AND s.status<>'PAID' AND s.due_date <= %s) d) x
        WHERE x.id=l.id AND l.status='ACTIVE'""", (db.today, db.today))
    return db.one("SELECT count(*) FILTER (WHERE days_past_due > 0) AS in_arrears, count(*) FILTER (WHERE stage=3) AS defaulted FROM lending.loans WHERE status='ACTIVE'")


def expected_loss(db: Db, pd_multiplier: float = 1, property_pct: float = 0) -> list[dict]:
    """IFRS 9 expected credit loss per loan: PD x LGD x EAD, 12 months in stage 1, lifetime in stages 2 and 3."""
    rows = db.all("""SELECT l.id, l.number, l.stage, l.current_pd, l.annual_rate, l.collateral_value, l.maturity_date, p.lgd, p.segment, p.revolving, l.principal, l.currency, b.balance,
          l.interest_accrued, c.display_name AS customer, c.id AS customer_id, fx.mid(l.currency, core.business_date()) AS mid
        FROM lending.loans l JOIN lending.products p ON p.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id JOIN crm.customers c ON c.id=l.customer_id
        WHERE l.status='ACTIVE' ORDER BY l.id""")
    out = []
    for r in rows:
        ead = r["balance"] + r["interest_accrued"] + ((r["principal"] - r["balance"]) * D("0.4") if r["revolving"] else 0)  # 40% credit conversion of the undrawn part
        pd = min(r["current_pd"] * D(str(pd_multiplier)), D(1))
        cover = r["collateral_value"] * D("0.7") * (1 + D(str(property_pct)) / 100)  # forced-sale value
        lgd = r["lgd"] if not r["collateral_value"] else min(max((ead - cover) / ead if ead else D(0), D("0.10")), D("0.9"))
        years = max(D((r["maturity_date"] - db.today).days) / 365, D(1))
        if r["stage"] == 1:
            loss = pd * lgd * ead
        elif r["stage"] == 2:
            v, loss, weight = 1 / (1 + r["annual_rate"]), D(0), D(1)  # weight: probability of having survived so far x discount
            for y in range(int(min(years, D(30))) or 1):  # exposure runs down linearly to maturity
                loss += pd * weight * lgd * ead * (1 - D(y) / years)
                weight *= (1 - pd) * v
            loss = min(loss, lgd * ead)
        else:
            loss = lgd * ead
        out.append({**r, "pd": pd, "lgd": round(lgd, 6), "ead": rnd(ead, r["currency"]), "ecl": rnd(loss, r["currency"]), "ecl_pln": rnd(loss * r["mid"])})
    return out


def provision(db: Db) -> dict:
    """Bring the allowance (GL 1290) to the calculated expected loss."""
    rows = expected_loss(db)
    db.many("""INSERT INTO lending.provisions(loan_id, run_date, stage, pd, lgd, ead, ecl, ecl_pln) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (loan_id, run_date) DO UPDATE SET stage=EXCLUDED.stage, pd=EXCLUDED.pd, lgd=EXCLUDED.lgd, ead=EXCLUDED.ead, ecl=EXCLUDED.ecl, ecl_pln=EXCLUDED.ecl_pln""",
            [(r["id"], db.today, r["stage"], r["pd"], r["lgd"], r["ead"], r["ecl"], r["ecl_pln"]) for r in rows])
    target = sum((r["ecl_pln"] for r in rows), D(0))
    acc = gl(db, "1290", "PLN")
    current = db.val("SELECT COALESCE(sum(credit_total-debit_total),0) FROM core.balances WHERE account_id=%s", (acc,))
    diff = target - current
    if diff:
        charge = gl(db, "5310", "PLN")
        n = db.val("SELECT count(*) FROM core.journals WHERE kind='PROVISION' AND booking_date=%s", (db.today,))
        post(db, "PROVISION", f"Odpisy na oczekiwane straty kredytowe {db.today}", [dr(charge if diff > 0 else acc, abs(diff), "PLN"), cr(acc if diff > 0 else charge, abs(diff), "PLN")], f"ecl:{db.today}:{n}")
    return {"loans": len(rows), "allowance": target, "change": diff}


def request_write_off(db: Db, loan_id: int, reason: str) -> dict:
    loan = db.need("SELECT l.*, b.balance FROM lending.loans l JOIN core.account_balances b ON b.account_id=l.account_id WHERE l.id=%s", (loan_id,))
    if loan["status"] != "ACTIVE" or loan["stage"] != 3:
        raise DomainError("INVALID_STATE", status=loan["status"], stage=loan["stage"])
    return approvals.request(db, "lending.write_off", "loan", loan_id, f"{loan['number']}: {reason}", "lending.approve", amount_pln=ledger.to_pln(db, loan["balance"], loan["currency"]), required=2, payload={"reason": reason})


@approvals.operation("lending.write_off")
def _write_off(db: Db, req: dict):
    loan = db.need("SELECT * FROM lending.loans WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    bal, ccy = ledger.balance(db, loan["account_id"])["balance"], loan["currency"]
    accrued = rnd(db.val("SELECT COALESCE(sum(interest-paid_interest),0) FROM lending.schedule WHERE loan_id=%s AND due_date <= %s", (loan["id"], db.today)) + loan["interest_accrued"], ccy)
    pln = ledger.to_pln(db, bal + accrued, ccy)
    entries = [cr(loan["account_id"], bal, ccy)] + ([cr(gl(db, "1410", ccy), accrued, ccy)] if accrued else [])
    if ccy == "PLN":
        entries.append(dr(gl(db, "1290", "PLN"), pln, "PLN"))
    else:
        entries += [dr(gl(db, "1610", ccy), bal + accrued, ccy), cr(gl(db, "1610", "PLN"), pln, "PLN"), dr(gl(db, "1290", "PLN"), pln, "PLN")]
    post(db, "WRITE_OFF", f"Spisanie kredytu {loan['number']}", entries, f"writeoff:{loan['id']}", reference=loan["number"], force=True)
    db.exec("UPDATE lending.loans SET status='WRITTEN_OFF' WHERE id=%s", (loan["id"],))
    db.exec("UPDATE core.accounts SET status='CLOSED', closed_on=%s WHERE id=%s", (db.today, loan["account_id"]))
    db.audit("loan.written_off", "loan", loan["id"], amount=bal, interest=accrued)

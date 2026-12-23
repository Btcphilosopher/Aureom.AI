"""KYC reviews, sanctions screening and AML transaction monitoring."""
from datetime import timedelta
from decimal import Decimal

from ...shared import approvals
from ...shared.calendar import add_months
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import mid

MATCH_THRESHOLD = 0.72
CHECKLIST = {"INDIVIDUAL": ["identity_document", "address", "source_of_funds", "purpose", "pep_declaration"],
             "COMPANY": ["registry_extract", "beneficial_owners", "representatives", "source_of_funds", "purpose", "pep_declaration"]}
RISK_ORDER = ["LOW", "MEDIUM", "HIGH", "PROHIBITED"]
REVIEW_MONTHS = {"LOW": 36, "MEDIUM": 24, "HIGH": 12}
SENSITIVE_INDUSTRIES = {"CRYPTO", "GAMBLING", "PRECIOUS_METALS", "CASH_INTENSIVE"}
GIIF_THRESHOLD_EUR = Decimal(15000)


def screen(db: Db, name: str, *, customer_id=None, payment_id=None) -> dict:
    """Fuzzy match against the sanctions and PEP lists. Every check is recorded, clear or not."""
    hit = db.one("""SELECT w.id, w.full_name, w.list_code, GREATEST(similarity(w.full_name, %s),
            (SELECT COALESCE(max(similarity(a, %s)), 0) FROM unnest(w.aliases) a)) AS score
        FROM compliance.watchlist w ORDER BY score DESC LIMIT 1""", (name, name))
    score = Decimal(str(round(hit["score"], 4))) if hit else Decimal(0)
    matched = score >= Decimal(str(MATCH_THRESHOLD))
    s = db.insert("compliance.screenings", subject=name, customer_id=customer_id, payment_id=payment_id, watchlist_id=hit["id"] if matched else None,
                  score=score, status="POTENTIAL_MATCH" if matched else "CLEAR")
    if matched:
        raise_alert(db, "SANCTIONS_MATCH" if hit["list_code"] != "PEP" else "PEP_MATCH", "CRITICAL" if hit["list_code"] != "PEP" else "MEDIUM",
                    customer_id=customer_id, payment_id=payment_id, name=name, listed=hit["full_name"], list=hit["list_code"], score=score, screening_id=s["id"])
    return {**s, "match": hit if matched else None}


def raise_alert(db: Db, rule: str, severity: str, *, customer_id=None, payment_id=None, **details) -> dict:
    a = db.insert("compliance.alerts", rule_code=rule, severity=severity, customer_id=customer_id, payment_id=payment_id, details=details)
    db.audit("alert.raised", "alert", a["id"], rule=rule, severity=severity)
    db.emit("compliance.alert", a["id"], rule=rule, severity=severity)
    return a


def minimum_risk(db: Db, customer_id: int) -> tuple[str, list[str]]:
    """Lowest risk class the facts allow. An analyst can propose a higher class, never a lower one."""
    c = db.need("""SELECT c.*, i.nationality, co.industry FROM crm.customers c LEFT JOIN crm.individuals i ON i.customer_id=c.id
        LEFT JOIN crm.companies co ON co.customer_id=c.id WHERE c.id=%s""", (customer_id,))
    countries = {c["country"], c["nationality"]} | {o["nationality"] for o in db.all("SELECT nationality FROM crm.beneficial_owners WHERE customer_id=%s", (customer_id,))}
    levels = {r["level"] for r in db.all("SELECT level FROM compliance.country_risk WHERE country = ANY(%s)", ([x for x in countries if x],))}
    pep = c["pep"] or db.val("SELECT bool_or(pep) FROM crm.beneficial_owners WHERE customer_id=%s", (customer_id,))
    reasons, level = [], "LOW"
    if countries - {"PL", None}:
        level, _ = "MEDIUM", reasons.append("FOREIGN_NEXUS")
    if c["industry"] in SENSITIVE_INDUSTRIES:
        level, _ = "HIGH", reasons.append("SENSITIVE_INDUSTRY")
    if pep:
        level, _ = "HIGH", reasons.append("PEP")
    if "HIGH" in levels:
        level, _ = "HIGH", reasons.append("HIGH_RISK_COUNTRY")
    if "PROHIBITED" in levels:
        level, _ = "PROHIBITED", reasons.append("PROHIBITED_COUNTRY")
    return level, reasons


def submit_review(db: Db, customer_id: int, checklist: dict[str, bool], proposed_risk: str, notes: str | None) -> dict:
    c = db.need("SELECT id, kind, display_name, kyc_status FROM crm.customers WHERE id=%s FOR UPDATE", (customer_id,))
    if c["kyc_status"] == "IN_REVIEW":
        raise DomainError("INVALID_STATE", status=c["kyc_status"])
    floor, reasons = minimum_risk(db, customer_id)
    if RISK_ORDER.index(proposed_risk) < RISK_ORDER.index(floor):
        raise DomainError("VALIDATION", field="proposed_risk", minimum=floor, reasons=reasons)
    required = CHECKLIST[c["kind"]]
    if set(checklist) != set(required):
        raise DomainError("VALIDATION", field="checklist", required=required)
    if not all(checklist.values()):
        raise DomainError("KYC_EVIDENCE_MISSING", missing=[k for k in required if not checklist[k]])
    if db.val("SELECT 1 FROM compliance.screenings WHERE customer_id=%s AND status IN ('POTENTIAL_MATCH','CONFIRMED')", (customer_id,)):
        raise DomainError("SCREENING_OPEN")
    if not db.val("SELECT 1 FROM compliance.screenings WHERE customer_id=%s", (customer_id,)) and screen(db, c["display_name"], customer_id=customer_id)["match"]:
        return {"status": "SCREENING_OPEN"}
    r = db.insert("compliance.kyc_reviews", customer_id=customer_id, due_diligence="ENHANCED" if proposed_risk == "HIGH" else "STANDARD",
                  checklist=checklist, proposed_risk=proposed_risk, notes=notes, created_by=db.user_id)
    db.exec("UPDATE crm.customers SET kyc_status='IN_REVIEW' WHERE id=%s", (customer_id,))
    approvals.request(db, "compliance.kyc_review", "kyc_review", r["id"], f"KYC · {c['display_name']} · {proposed_risk}", "compliance.approve",
                      payload={"customer_id": customer_id, "risk": proposed_risk, "reasons": reasons}, required=2 if proposed_risk == "HIGH" else 1)
    return r


def _reject_review(db: Db, req: dict, comment):
    r = db.one("UPDATE compliance.kyc_reviews SET status='REJECTED', decided_by=%s, decided_at=now() WHERE id=%s RETURNING customer_id", (db.user_id, int(req["entity_id"])))
    db.exec("UPDATE crm.customers SET kyc_status='REJECTED' WHERE id=%s", (r["customer_id"],))
    db.audit("kyc.rejected", "customer", r["customer_id"], comment=comment)


@approvals.operation("compliance.kyc_review", on_reject=_reject_review)
def _approve_review(db: Db, req: dict):
    r = db.one("UPDATE compliance.kyc_reviews SET status='APPROVED', decided_by=%s, decided_at=now() WHERE id=%s RETURNING *", (db.user_id, int(req["entity_id"])))
    if r["proposed_risk"] == "PROHIBITED":
        db.exec("UPDATE crm.customers SET kyc_status='REJECTED', risk_class='PROHIBITED' WHERE id=%s", (r["customer_id"],))
    else:
        db.exec("""UPDATE crm.customers SET kyc_status='VERIFIED', risk_class=%s, kyc_verified_by=%s, kyc_verified_at=now(), kyc_next_review=%s WHERE id=%s""",
                (r["proposed_risk"], db.user_id, add_months(db.today, REVIEW_MONTHS[r["proposed_risk"]]), r["customer_id"]))
    db.audit("kyc.approved", "customer", r["customer_id"], risk=r["proposed_risk"], review=r["id"])
    db.emit("customer.kyc_changed", r["customer_id"], risk=r["proposed_risk"])


def require_verified(db: Db, customer_id: int):
    c = db.need("SELECT kyc_status, status FROM crm.customers WHERE id=%s", (customer_id,))
    if c["kyc_status"] != "VERIFIED" or c["status"] != "ACTIVE":
        raise DomainError("KYC_REQUIRED", kyc_status=c["kyc_status"], status=c["status"])


def expire_reviews(db: Db) -> int:
    rows = db.all("UPDATE crm.customers SET kyc_status='EXPIRED' WHERE kyc_status='VERIFIED' AND kyc_next_review < %s RETURNING id", (db.today,))
    for r in rows:
        raise_alert(db, "KYC_REVIEW_OVERDUE", "MEDIUM", customer_id=r["id"])
    return len(rows)


def monitor_payment(db: Db, p: dict, customer_id: int | None) -> list[str]:
    """Rule-based transaction monitoring. Alerts are for analysts to judge; they do not accuse anyone."""
    rules = []
    amount_pln = p["amount"] * mid(db, p["currency"])
    threshold = GIIF_THRESHOLD_EUR * mid(db, "EUR")
    account = p["creditor_account_id"] if p["direction"] == "IN" else p["debtor_account_id"]

    def hit(rule, severity, **d):
        rules.append(rule)
        raise_alert(db, rule, severity, customer_id=customer_id, payment_id=p["id"], amount_pln=round(amount_pln, 2), **d)

    if amount_pln >= threshold and p["rail"] == "SWIFT":
        hit("LARGE_CROSS_BORDER", "LOW", threshold_pln=round(threshold, 2))
    near = db.one("""SELECT count(*) AS n, COALESCE(sum(amount * fx.mid(currency, core.business_date())), 0) AS total FROM payments.payments
        WHERE debtor_account_id=%s AND status NOT IN ('REJECTED','CANCELLED','FAILED') AND created_at > now() - interval '1 day' AND booked_on = core.business_date()
          AND amount * fx.mid(currency, core.business_date()) BETWEEN %s AND %s""", (account, threshold * Decimal("0.7"), threshold))
    if p["direction"] != "IN" and near["n"] >= 3 and near["total"] > threshold:
        hit("STRUCTURING", "HIGH", count=near["n"], total_pln=round(near["total"], 2))
    level = db.val("SELECT level FROM compliance.country_risk WHERE country=%s", (p["creditor_country"],))
    if level:
        hit("HIGH_RISK_COUNTRY", "HIGH", country=p["creditor_country"])
    if customer_id:
        c = db.one("""SELECT c.risk_class, c.kind, i.monthly_income, co.annual_revenue, i.birth_date FROM crm.customers c LEFT JOIN crm.individuals i ON i.customer_id=c.id
            LEFT JOIN crm.companies co ON co.customer_id=c.id WHERE c.id=%s""", (customer_id,))
        profile = c["monthly_income"] if c["kind"] == "INDIVIDUAL" else (c["annual_revenue"] or 0) / 12
        if profile and amount_pln > profile * 10 and amount_pln > 50000:
            hit("OUT_OF_PROFILE", "MEDIUM", monthly_profile=round(profile, 2))
        if c["risk_class"] == "HIGH" and amount_pln >= threshold:
            hit("HIGH_RISK_CUSTOMER", "MEDIUM")
    return rules


def resolve_screening(db: Db, screening_id: int, confirmed: bool, resolution: str) -> dict:
    s = db.need("SELECT * FROM compliance.screenings WHERE id=%s FOR UPDATE", (screening_id,))
    if s["status"] != "POTENTIAL_MATCH":
        raise DomainError("INVALID_STATE", status=s["status"])
    s = db.one("UPDATE compliance.screenings SET status=%s, resolved_by=%s, resolved_at=now(), resolution=%s WHERE id=%s RETURNING *",
               ("CONFIRMED" if confirmed else "FALSE_POSITIVE", db.user_id, resolution, screening_id))
    if confirmed and s["customer_id"]:  # freeze funds: Regulation (EU) 269/2014 and equivalents
        db.exec("UPDATE core.accounts SET block_debit=true, block_credit=true WHERE customer_id=%s AND status<>'CLOSED'", (s["customer_id"],))
        db.exec("UPDATE crm.customers SET kyc_status='REJECTED', risk_class='PROHIBITED' WHERE id=%s", (s["customer_id"],))
    db.audit("screening.resolved", "screening", screening_id, confirmed=confirmed, resolution=resolution)
    if s["payment_id"]:
        from ..payments.service import release_hold
        release_hold(db, s["payment_id"], allow=not confirmed)
    return s


def close_alert(db: Db, alert_id: int, status: str, outcome: str) -> dict:
    a = db.need("SELECT * FROM compliance.alerts WHERE id=%s FOR UPDATE", (alert_id,))
    if a["status"] in ("DISMISSED", "REPORTED"):
        raise DomainError("INVALID_STATE", status=a["status"])
    ref = f"GIIF/{db.today:%Y}/{alert_id:06d}" if status == "REPORTED" else None
    a = db.one("""UPDATE compliance.alerts SET status=%s, outcome=%s, sar_reference=%s, assigned_to=COALESCE(assigned_to,%s),
        closed_at = CASE WHEN %s IN ('DISMISSED','REPORTED') THEN now() END WHERE id=%s RETURNING *""", (status, outcome, ref, db.user_id, status, alert_id))
    db.audit("alert." + status.lower(), "alert", alert_id, outcome=outcome, sar_reference=ref)
    return a


def gdpr_export(db: Db, customer_id: int) -> dict:
    """Art. 15 / 20 GDPR: everything held about the customer, in a machine-readable form."""
    from ..customers.service import full_profile
    return {"profile": full_profile(db, customer_id, sensitive=True),
            "accounts": db.all("SELECT number, product_code, currency, status, opened_on, closed_on FROM core.accounts WHERE customer_id=%s", (customer_id,)),
            "transactions": db.all("""SELECT j.txn_id, e.booking_date, a.number, e.side, e.amount, e.currency, j.description FROM core.entries e
                JOIN core.journals j ON j.id=e.journal_id JOIN core.accounts a ON a.id=e.account_id WHERE a.customer_id=%s ORDER BY e.id""", (customer_id,)),
            "messages": db.all("SELECT sent_at, from_bank, subject, body FROM crm.messages WHERE customer_id=%s ORDER BY id", (customer_id,)),
            "consents": db.all("SELECT tpp_name, scope, granted_at, expires_at, revoked_at FROM compliance.psd2_consents WHERE customer_id=%s", (customer_id,)),
            "retention": "AML Act Art. 49: five years after the end of the relationship; accounting records: Accounting Act Art. 74."}


def complete_gdpr(db: Db, request_id: int, outcome: str, refuse: bool) -> dict:
    r = db.need("SELECT * FROM compliance.gdpr_requests WHERE id=%s FOR UPDATE", (request_id,))
    if r["status"] != "OPEN":
        raise DomainError("INVALID_STATE", status=r["status"])
    if r["kind"] == "ERASURE" and not refuse:
        # Erasure yields to statutory retention: only possible when the relationship has ended.
        last = db.val("SELECT max(closed_on) FROM core.accounts WHERE customer_id=%s", (r["customer_id"],))
        if db.val("SELECT 1 FROM core.accounts WHERE customer_id=%s AND status<>'CLOSED'", (r["customer_id"],)) or (last and last > db.today - timedelta(days=5 * 365)):
            raise DomainError("INVALID_STATE", reason="retention_period")
        db.exec("""UPDATE crm.customers SET display_name='—', email=NULL, phone=NULL, street=NULL, city=NULL, postcode=NULL, status='ERASED' WHERE id=%s""", (r["customer_id"],))
        db.exec("""UPDATE crm.individuals SET first_name='—', last_name='—', birth_date='1900-01-01', pesel_enc=NULL, pesel_index=NULL, id_doc_enc=NULL,
            occupation=NULL, monthly_income=NULL WHERE customer_id=%s""", (r["customer_id"],))
    r = db.one("UPDATE compliance.gdpr_requests SET status=%s, outcome=%s, closed_at=now() WHERE id=%s RETURNING *", ("REFUSED" if refuse else "COMPLETED", outcome, request_id))
    db.audit("gdpr." + r["status"].lower(), "customer", r["customer_id"], kind=r["kind"], outcome=outcome)
    return r

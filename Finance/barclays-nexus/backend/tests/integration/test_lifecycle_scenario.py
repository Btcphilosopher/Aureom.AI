"""Mandatory scenario (spec Part XVI), Phase 1 slice: British Energy Holdings Ltd hedges £500m of energy spend.

Steps covered now: 1 create client · 2 register opportunity · 4 build terms (free-form until the Phase 3 package
builder) · 8 risk approval · 10 review/approve (legal & compliance sign-off) · 11 simulated execution · 15 monitor
(dashboard/list) · 17 close. Steps 3, 5–7, 9, 12–14, 16 need Phases 2–5 and are listed in DEVELOPMENT_PLAN.md.

Along the way it proves the controls: guards, version-bound approvals, maker-checker, four-eyes, locked terms,
optimistic locking, audit-chain integrity and the complete event history.
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from nexus.core import clock
from nexus.modules.deal import service as deals
from nexus.platform.iam import service as iam
from nexus.platform.iam.models import User
from tests.conftest import PASSWORD, unique
from tests.integration.helpers import approval, decide, desk_id, move, ok_move, refresh


def _actor(db, username):
    return iam.build_actor(db, db.execute(select(User).where(User.username == username)).scalar_one(), None)


def test_british_energy_holdings_end_to_end(api, db):
    today = clock.today()

    # 1. Create the client; compliance completes KYC and activates it.
    r = api.post("j.whitmore", "/api/v1/clients", {
        "legal_name": "British Energy Holdings Ltd", "short_name": "BEH", "country_of_incorporation": "GB",
        "industry_sector": "Energy Supply", "client_type": "CORPORATE", "internal_credit_rating": "BBB+",
        "risk_classification": "MEDIUM", "notes": "Synthetic scenario client (spec Part XVI)."})
    assert r.status_code == 201, r.text
    beh = r.json()
    assert beh["status"] == "PROSPECT" and beh["relationship_manager_name"] == "James Whitmore"
    beh = api.patch("e.walsh", f"/api/v1/clients/{beh['reference']}", {
        "expected_row_version": beh["row_version"], "kyc_status": "APPROVED", "status": "ACTIVE",
        "kyc_review_due": (today + timedelta(days=365)).isoformat()}).json()
    assert beh["status"] == "ACTIVE"

    # 2. Register the opportunity on the Transaction Record (terms not yet known).
    r = api.post("j.whitmore", "/api/v1/transactions", {
        "title": "£500m energy expenditure hedge", "client_id": beh["id"], "desk_id": desk_id(api, "COMM-LDN"),
        "product_family": "COMMODITIES", "product_type": "Energy hedge package",
        "description": "Hedge of FY27–FY29 gas, power and oil-linked expenditure.",
        "indicative_revenue": "1250000", "indicative_revenue_currency": "GBP"})
    assert r.status_code == 201, r.text
    txn = r.json()
    assert txn["stage"] == "ORIGINATION" and txn["version"] == 1
    assert txn["reference"].startswith(f"NTX-{today.year}-")

    txn = ok_move(api, "j.whitmore", txn, "STRUCTURING")

    # 4. Structuring: guard blocks pricing until economic terms are complete.
    r = move(api, "a.novak", txn, "PRICING")
    assert r.status_code == 409 and r.json()["code"] == "GUARD_FAILED"
    assert "Economic terms incomplete: notional, currency, maturity date" in r.json()["blockers"]
    assert api.patch("j.whitmore", f"/api/v1/transactions/{txn['reference']}",
                     {"expected_row_version": txn["row_version"], "notional": "1"}).status_code == 403
    effective, maturity = today + timedelta(days=30), today + timedelta(days=30 + 3 * 365)
    r = api.patch("a.novak", f"/api/v1/transactions/{txn['reference']}", {
        "expected_row_version": txn["row_version"], "notional": "500000000", "currency": "GBP",
        "effective_date": effective.isoformat(), "maturity_date": maturity.isoformat(),
        "terms": {"legs": ["NBP gas swap (60%)", "UK baseload power swap (25%)", "Brent collar (15%)"],
                  "settlement": "Cash", "payment_frequency": "Monthly"}})
    assert r.status_code == 200, r.text
    txn = r.json()
    assert txn["version"] == 2 and txn["events"][-1]["event_type"] == "TERMS_AMENDED"
    assert set(txn["events"][-1]["data"]["diff"]) == {"notional", "currency", "effective_date", "maturity_date", "terms"}

    txn = ok_move(api, "a.novak", txn, "PRICING")
    txn = ok_move(api, "a.novak", txn, "RISK_REVIEW")
    risk, credit = approval(api, txn, "RISK"), approval(api, txn, "CREDIT")
    assert risk["subject_version"] == 2

    # 8. Risk approval with maker-checker: requester and owner cannot decide; deciders need the permission.
    assert decide(api, "a.novak", risk).status_code == 403  # requester (and lacks permission)
    assert decide(api, "j.whitmore", risk).status_code == 403  # owner
    assert decide(api, "h.brandt", risk).status_code == 403  # credit officer cannot decide risk
    assert decide(api, "s.reyes", risk, comment="").status_code == 422
    assert decide(api, "s.reyes", risk).json()["status"] == "APPROVED"
    assert decide(api, "s.reyes", risk).json()["code"] == "APPROVAL_CLOSED"
    r = decide(api, "h.brandt", credit, "REJECT", "Unsecured exposure too large for BBB+; require CSA and lower notional.")
    assert r.json()["status"] == "REJECTED"

    # Rejection blocks documentation; terms are locked under review; reopening needs a reason.
    txn = refresh(api, txn)
    r = move(api, "a.novak", txn, "DOCUMENTATION")
    assert r.status_code == 409 and "Credit approval for version 2 not granted" in r.json()["blockers"]
    r = api.patch("a.novak", f"/api/v1/transactions/{txn['reference']}", {"expected_row_version": txn["row_version"], "notional": "1"})
    assert r.status_code == 409 and r.json()["code"] == "TERMS_LOCKED"
    assert move(api, "a.novak", txn, "STRUCTURING").json()["blockers"] == ["A reason is required"]
    txn = ok_move(api, "a.novak", txn, "STRUCTURING", reason="Credit requires CSA and reduced notional")

    # Re-structure → version 3; version-2 approvals no longer count.
    txn = api.patch("a.novak", f"/api/v1/transactions/{txn['reference']}", {
        "expected_row_version": txn["row_version"], "notional": "400000000",
        "terms": {"legs": ["NBP gas swap", "UK power swap", "Brent collar"], "collateral": "Two-way CSA, daily VM"}}).json()
    assert txn["version"] == 3
    txn = ok_move(api, "a.novak", txn, "PRICING")
    txn = ok_move(api, "a.novak", txn, "RISK_REVIEW")

    # Four eyes across functions: one person decides at most one approval per version.
    dual = unique("dual").lower().replace(" ", ".")
    assert api.post("m.ellis", "/api/v1/admin/users", {
        "username": dual, "email": f"{dual}@nexus.example", "full_name": "Dual Role Officer", "password": PASSWORD,
        "roles": ["RISK_OFFICER", "LEGAL_COUNSEL"]}).status_code == 201
    assert decide(api, dual, approval(api, txn, "RISK")).json()["status"] == "APPROVED"
    assert decide(api, "h.brandt", approval(api, txn, "CREDIT"), comment="Approved with CSA at reduced notional.").status_code == 200

    txn = ok_move(api, "a.novak", refresh(api, txn), "DOCUMENTATION")
    legal = approval(api, txn, "LEGAL")
    r = decide(api, dual, legal)
    assert r.status_code == 403 and r.json()["code"] == "SEGREGATION_OF_DUTIES"
    assert "already decided risk approval" in r.json()["detail"]
    assert decide(api, "c.adeyemi", legal).status_code == 200
    r = move(api, "c.adeyemi", refresh(api, txn), "EXECUTION")
    assert r.json()["blockers"] == ["Compliance approval for version 3 not granted"]
    assert decide(api, "e.walsh", approval(api, txn, "COMPLIANCE")).status_code == 200

    # Optimistic locking.
    stale = refresh(api, txn)
    txn = ok_move(api, "c.adeyemi", stale, "EXECUTION")
    r = move(api, "c.adeyemi", stale, "STRUCTURING", reason="late change")
    assert r.status_code == 409 and r.json()["code"] == "STALE_VERSION"

    # 11. Simulated execution by the desk trader.
    assert move(api, "l.fischer", txn, "LIVE").json()["blockers"] == ["A trade date is required"]
    future = (today + timedelta(days=1)).isoformat()
    assert move(api, "l.fischer", txn, "LIVE", trade_date=future).json()["blockers"] == ["Trade date cannot be in the future"]
    assert move(api, "o.mensah", txn, "LIVE", trade_date=today.isoformat()).status_code == 404  # other desk
    txn = ok_move(api, "l.fischer", txn, "LIVE", trade_date=today.isoformat())
    assert txn["trade_date"] == today.isoformat()
    assert move(api, "g.moreau", txn, "MATURED").json()["blockers"] == [f"Maturity date {maturity.isoformat()} not reached"]

    # 15. Monitoring: the live trade appears in lists and the dashboard.
    live = api.get("r.okafor", "/api/v1/transactions", params={"stage": "LIVE", "q": "British Energy"}).json()
    assert [t["reference"] for t in live["items"]] == [txn["reference"]]
    activity = api.get("r.okafor", "/api/v1/dashboard/executive").json()["recent_activity"]
    assert any(a["reference"] == txn["reference"] for a in activity)

    # 17. Time passes to maturity (service layer under a frozen clock), operations matures and closes.
    with clock.frozen_at(datetime.combine(maturity + timedelta(days=1), datetime.min.time(), UTC)):
        ops = _actor(db, "g.moreau")
        t = deals.transition(db, ops, txn["id"], target="MATURED", expected_row_version=txn["row_version"])
        t = deals.transition(db, ops, txn["id"], target="CLOSED", expected_row_version=t.row_version)
        db.commit()
    final = refresh(api, txn)
    assert final["stage"] == "CLOSED" and final["transitions"] == []

    # Complete, ordered history on one record.
    stages = [e["to_stage"] for e in final["events"] if e["event_type"] == "STAGE_CHANGED"]
    assert stages == ["STRUCTURING", "PRICING", "RISK_REVIEW", "STRUCTURING", "PRICING", "RISK_REVIEW",
                      "DOCUMENTATION", "EXECUTION", "LIVE", "MATURED", "CLOSED"]
    assert [e["sequence"] for e in final["events"]] == list(range(1, len(final["events"]) + 1))
    decisions = [(e["data"]["type"], e["data"]["decision"], e["version"]) for e in final["events"] if e["event_type"] == "APPROVAL_DECIDED"]
    assert decisions == [("RISK", "APPROVED", 2), ("CREDIT", "REJECTED", 2), ("RISK", "APPROVED", 3),
                         ("CREDIT", "APPROVED", 3), ("LEGAL", "APPROVED", 3), ("COMPLIANCE", "APPROVED", 3)]

    # Audit chain intact after the whole workflow.
    v = api.post("n.kowalski", "/api/v1/audit/verify").json()
    assert v["valid"] is True and v["events_checked"] > 400
    trail = api.get("n.kowalski", "/api/v1/audit/events", params={"resource_ref": txn["reference"], "page_size": 200}).json()
    assert {e["action"] for e in trail["items"]} >= {"transaction.created", "transaction.amended", "transaction.transition"}


def test_cancellation_withdraws_pending_approvals(api):
    from tests.integration.helpers import new_active_client, new_transaction

    c = new_active_client(api)
    txn = new_transaction(api, c["id"])
    txn = ok_move(api, "j.whitmore", txn, "STRUCTURING")
    txn = ok_move(api, "a.novak", txn, "PRICING")
    txn = ok_move(api, "a.novak", txn, "RISK_REVIEW")
    assert move(api, "a.novak", txn, "CANCELLED").json()["blockers"] == ["A reason is required"]
    txn = ok_move(api, "j.whitmore", txn, "CANCELLED", reason="Client chose another provider")
    statuses = {a["approval_type"]: a["status"] for a in api.get("e.walsh", "/api/v1/approvals", params={"subject_ref": txn["reference"]}).json()["items"]}
    assert statuses == {"RISK": "WITHDRAWN", "CREDIT": "WITHDRAWN"}
    assert txn["closure_reason"] == "Client chose another provider" and txn["transitions"] == []


def test_submission_requires_approved_kyc(api):
    from tests.integration.helpers import new_transaction

    r = api.post("j.whitmore", "/api/v1/clients", {"legal_name": unique("Onboarding Co Ltd"), "country_of_incorporation": "GB",
                                                   "industry_sector": "Retail", "client_type": "CORPORATE"})
    txn = new_transaction(api, r.json()["id"])
    txn = ok_move(api, "j.whitmore", txn, "STRUCTURING")
    txn = ok_move(api, "a.novak", txn, "PRICING")
    r = move(api, "a.novak", txn, "RISK_REVIEW")
    assert r.status_code == 409
    assert set(r.json()["blockers"]) == {"Client KYC is not started", "Client status is prospect"}
    # The UI sees the same blockers before trying.
    detail = refresh(api, txn)
    option = next(o for o in detail["transitions"] if o["target"] == "RISK_REVIEW")
    assert option["permitted"] and not option["allowed"] and option["blockers"] == r.json()["blockers"]


def test_amendment_validation(api):
    from tests.integration.helpers import new_active_client, new_transaction

    txn = new_transaction(api, new_active_client(api)["id"])
    ref, rv = txn["reference"], txn["row_version"]
    bad = api.patch("j.whitmore", f"/api/v1/transactions/{ref}", {"expected_row_version": rv, "maturity_date": "2026-01-01"})
    assert bad.json()["code"] == "INVALID_DATES"
    assert api.patch("j.whitmore", f"/api/v1/transactions/{ref}", {"expected_row_version": rv, "currency": "XXX"}).json()["code"] == "UNKNOWN_CURRENCY"
    assert api.patch("j.whitmore", f"/api/v1/transactions/{ref}", {"expected_row_version": rv, "notional": "-5"}).status_code == 422
    ok = api.patch("j.whitmore", f"/api/v1/transactions/{ref}", {"expected_row_version": rv, "title": "Renamed enquiry"}).json()
    assert ok["title"] == "Renamed enquiry" and ok["version"] == 1  # descriptive change keeps the terms version
    assert ok["events"][-1]["event_type"] == "DETAILS_UPDATED"
    assert date.fromisoformat(ok["maturity_date"]) > date.fromisoformat(ok["effective_date"])
    # null clears optional fields; required ones are refused cleanly (never a database error).
    for field in ("title", "terms", "product_type"):
        r = api.patch("j.whitmore", f"/api/v1/transactions/{ref}", {"expected_row_version": ok["row_version"], field: None})
        assert r.status_code == 422 and r.json()["code"] == "REQUIRED_FIELD", (field, r.text)
    cleared = api.patch("j.whitmore", f"/api/v1/transactions/{ref}",
                        {"expected_row_version": ok["row_version"], "description": None})
    assert cleared.status_code == 200 and cleared.json()["description"] is None

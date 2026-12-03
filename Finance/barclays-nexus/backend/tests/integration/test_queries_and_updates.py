"""List filters, paging, partial updates that clear fields, and the staff directory."""

import re
from datetime import datetime, timedelta

from nexus.core import clock
from nexus.modules.deal.models import PRE_TRADE_STAGES, STALE_AFTER_DAYS
from tests.integration.helpers import new_active_client

PRE_TRADE = {s.value for s in PRE_TRADE_STAGES}


def test_stale_filter_agrees_with_dashboard_alert(api):
    """The dashboard's STALE_PIPELINE link must open exactly the transactions the alert counted."""
    cutoff = clock.now() - timedelta(days=STALE_AFTER_DAYS)
    seen_any = False
    for user in ("r.okafor", "j.whitmore", "l.fischer", "o.mensah"):
        page = api.get(user, "/api/v1/transactions", params={"stale": True, "page_size": 200}).json()
        for t in page["items"]:
            assert t["stage"] in PRE_TRADE
            assert datetime.fromisoformat(t["updated_at"]) <= cutoff
        alerts = {a["code"]: a for a in api.get(user, "/api/v1/dashboard/executive").json()["alerts"]}
        if page["total"]:
            seen_any = True
            alert = alerts["STALE_PIPELINE"]
            assert int(re.match(r"(\d+)", alert["title"]).group(1)) == page["total"]
            assert alert["link"] == "/transactions?stale=1"
        else:
            assert "STALE_PIPELINE" not in alerts
    assert seen_any, "seed should contain at least one stale pre-trade transaction"
    everything = api.get("r.okafor", "/api/v1/transactions", params={"page_size": 200}).json()["total"]
    assert api.get("r.okafor", "/api/v1/transactions", params={"stale": True}).json()["total"] < everything


def test_client_optional_fields_can_be_cleared_but_required_ones_cannot(api):
    c = new_active_client(api)
    r = api.patch("j.whitmore", f"/api/v1/clients/{c['reference']}",
                  {"expected_row_version": c["row_version"], "short_name": "Shorty", "notes": "Coverage note"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert (c["short_name"], c["notes"]) == ("Shorty", "Coverage note")

    # Explicit null and blank text both clear; omitted fields are untouched.
    r = api.patch("j.whitmore", f"/api/v1/clients/{c['reference']}",
                  {"expected_row_version": c["row_version"], "short_name": None, "notes": "  "})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["short_name"] is None and c["notes"] is None
    assert c["internal_credit_rating"] == "BBB"

    r = api.patch("j.whitmore", f"/api/v1/clients/{c['reference']}",
                  {"expected_row_version": c["row_version"], "industry_sector": None})
    assert r.status_code == 422 and r.json()["code"] == "REQUIRED_FIELD"

    # Clearing a compliance field is still a compliance action.
    r = api.patch("j.whitmore", f"/api/v1/clients/{c['reference']}",
                  {"expected_row_version": c["row_version"], "kyc_review_due": None})
    assert r.status_code == 403
    r = api.patch("e.walsh", f"/api/v1/clients/{c['reference']}",
                  {"expected_row_version": c["row_version"], "kyc_review_due": None})
    assert r.status_code == 200 and r.json()["kyc_review_due"] is None

    items = api.get("n.kowalski", "/api/v1/audit/events",
                    params={"resource_ref": c["reference"], "action": "client.updated"}).json()["items"]
    assert any("short_name" in (e["details"] or {}) and e["details"]["short_name"]["to"] is None for e in items)


def test_staff_directory_is_minimal_and_permissioned(api):
    r = api.get("j.whitmore", "/api/v1/directory/users", params={"role": "RELATIONSHIP_MANAGER"})
    assert r.status_code == 200, r.text
    people = r.json()
    assert {"j.whitmore", "p.sharma"} <= {p["username"] for p in people}
    assert all("RELATIONSHIP_MANAGER" in p["roles"] for p in people)
    assert set(people[0]) == {"id", "username", "full_name", "job_title", "desk_code", "roles"}  # no email/lock/MFA
    assert api.get("j.whitmore", "/api/v1/directory/users", params={"role": "NOPE"}).status_code == 422
    assert api.get("j.whitmore", "/api/v1/directory/users", params={"q": "%"}).json() == []  # wildcards escaped
    # Control functions without client/deal creation rights do not get the directory.
    assert api.get("s.reyes", "/api/v1/directory/users").status_code == 403


def test_approvals_are_paged(api):
    first = api.get("r.okafor", "/api/v1/approvals", params={"page_size": 5}).json()
    assert first["page"] == 1 and first["page_size"] == 5 and len(first["items"]) == 5
    assert first["total"] > 5
    second = api.get("r.okafor", "/api/v1/approvals", params={"page_size": 5, "page": 2}).json()
    assert not {a["reference"] for a in first["items"]} & {a["reference"] for a in second["items"]}
    every = api.get("r.okafor", "/api/v1/approvals", params={"page_size": 200}).json()
    assert len(every["items"]) == every["total"] == first["total"]
    # Pending first, then most recent.
    statuses = [a["status"] for a in every["items"]]
    assert statuses == sorted(statuses, key=lambda s: s != "PENDING")

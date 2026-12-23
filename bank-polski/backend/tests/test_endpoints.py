"""Every read endpoint answers for every kind of user: with data, or with a refusal, never with an error."""
import re

import pytest


@pytest.fixture(scope="module")
def reads(http):
    from bankpolski.shared.db import transaction
    with transaction() as db:
        def first(table, where="true"):
            return db.val(f"SELECT min(id) FROM {table} WHERE {where}")  # table names are fixed below
        ids = {"customer_id": first("crm.customers"), "account_id": first("core.accounts", "kind='CUSTOMER'"), "journal_id": first("core.journals"), "payment_id": first("payments.payments"), "loan_id": first("lending.loans"), "application_id": first("lending.applications"),
               "security_id": first("invest.securities"), "portfolio_id": first("invest.portfolios"), "report_id": first("reporting.reports"), "period_id": first("accounting.periods"), "card_id": first("core.cards"), "branch_id": first("org.branches"),
               "batch_id": first("payments.batches"), "gl_code": "1020", "name": "CFO"}
    out = []
    for path, operations in http.app.openapi()["paths"].items():
        if "get" not in operations or not path.startswith("/api/v1"):
            continue
        query = {}
        for p in operations["get"].get("parameters", []):
            if p["in"] == "query" and p.get("required") and re.search("date|from|to|^on$|start|end", p["name"]):
                query[p["name"]] = "2026-06-01" if re.search("from|start", p["name"]) else "2026-06-12"
        out.append((re.sub(r"\{(\w+)\}", lambda m: str(ids.get(m[1]) or 1), path.removeprefix("/api/v1")), query))
    assert len(out) > 100
    return out


@pytest.mark.parametrize("username", ["ceo", "auditor", "klient", "firma"])
def test_no_read_fails(api, reads, username):
    client = api(username)
    failed = [(path, r.status_code, r.text[:200]) for path, query in reads for r in [client.get(path, params=query)] if r.status_code not in (200, 403, 404, 422)]
    assert not failed
    if username in ("ceo", "auditor"):
        assert sum(client.get(path, params=query).status_code == 200 for path, query in reads[:40]) > 20

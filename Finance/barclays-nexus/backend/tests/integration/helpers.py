"""Shared integration-test workflows built only on the public API."""

from __future__ import annotations

import uuid
from typing import Any

from nexus.modules.crm.policy import lei_with_check_digits
from tests.conftest import Api, unique


def desk_id(api: Api, code: str, user: str = "a.novak") -> str:
    desks = api.get(user, "/api/v1/refdata/desks").json()
    return next(d["id"] for d in desks if d["code"] == code)


def new_active_client(api: Api, *, rm: str = "j.whitmore", restricted: bool = False, name: str | None = None) -> dict[str, Any]:
    body = {
        "legal_name": name or unique("Test Client Ltd"),
        "country_of_incorporation": "GB",
        "industry_sector": "Utilities",
        "client_type": "CORPORATE",
        "internal_credit_rating": "BBB",
        "is_restricted": restricted,
        "lei": lei_with_check_digits("SYNTTEST" + uuid.uuid4().hex[:10].upper()),
    }
    r = api.post(rm, "/api/v1/clients", body)
    assert r.status_code == 201, r.text
    c = r.json()
    r = api.patch("e.walsh", f"/api/v1/clients/{c['reference']}",
                  {"expected_row_version": c["row_version"], "kyc_status": "APPROVED", "status": "ACTIVE",
                   "kyc_review_due": "2027-12-31"})
    assert r.status_code == 200, r.text
    return r.json()


def new_transaction(api: Api, client_id: str, *, owner: str = "j.whitmore", desk: str = "COMM-LDN",
                    complete: bool = True, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "title": unique("Energy hedge"), "client_id": client_id, "desk_id": desk_id(api, desk, owner),
        "product_family": "COMMODITIES", "product_type": "Natural gas swap",
        "terms": {"structure": "Fixed-for-floating monthly"},
    }
    if complete:
        body |= {"notional": "250000000", "currency": "GBP", "effective_date": "2027-01-04", "maturity_date": "2028-12-29"}
    body |= overrides
    r = api.post(owner, "/api/v1/transactions", body)
    assert r.status_code == 201, r.text
    return r.json()


def move(api: Api, user: str, txn: dict[str, Any], target: str, **extra: Any):  # noqa: ANN201
    return api.post(user, f"/api/v1/transactions/{txn['reference']}/transitions",
                    {"target": target, "expected_row_version": txn["row_version"], **extra})


def ok_move(api: Api, user: str, txn: dict[str, Any], target: str, **extra: Any) -> dict[str, Any]:
    r = move(api, user, txn, target, **extra)
    assert r.status_code == 200, r.text
    assert r.json()["stage"] == target
    return r.json()


def approval(api: Api, txn: dict[str, Any], approval_type: str, status: str = "PENDING", user: str = "e.walsh") -> dict[str, Any]:
    items = api.get(user, "/api/v1/approvals", params={"subject_ref": txn["reference"]}).json()["items"]
    matches = [a for a in items if a["approval_type"] == approval_type and a["status"] == status
               and a["subject_version"] == txn["version"]]
    assert matches, f"no {status} {approval_type} approval for {txn['reference']} v{txn['version']}: {items}"
    return matches[0]


def decide(api: Api, user: str, appr: dict[str, Any], decision: str = "APPROVE", comment: str = "Reviewed and approved."):  # noqa: ANN201
    return api.post(user, f"/api/v1/approvals/{appr['reference']}/decision", {"decision": decision, "comment": comment})


def refresh(api: Api, txn: dict[str, Any], user: str = "a.novak") -> dict[str, Any]:
    r = api.get(user, f"/api/v1/transactions/{txn['reference']}")
    assert r.status_code == 200, r.text
    return r.json()

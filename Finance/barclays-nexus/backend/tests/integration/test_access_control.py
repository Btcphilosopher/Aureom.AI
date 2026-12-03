"""RBAC, ABAC (desk scoping, information barrier) and segregation of duties."""

import itertools

from sqlalchemy import select

from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal import policy
from nexus.modules.deal.models import Transaction
from nexus.platform.audit.models import AuditEvent
from nexus.platform.iam import service as iam
from nexus.platform.iam.models import User
from tests.integration.helpers import new_active_client, new_transaction

USERS = ["r.okafor", "j.whitmore", "p.sharma", "d.laurent", "a.novak", "k.tanaka", "l.fischer", "o.mensah",
         "s.reyes", "h.brandt", "c.adeyemi", "e.walsh", "g.moreau", "n.kowalski"]


def test_permission_denied_is_audited_after_rollback(api, db):
    r = api.get("l.fischer", "/api/v1/admin/users")
    assert r.status_code == 403 and r.json()["code"] == "PERMISSION_DENIED"
    denial = db.execute(select(AuditEvent).where(AuditEvent.action == "access.denied",
                                                 AuditEvent.actor_username == "l.fischer")
                        .order_by(AuditEvent.id.desc())).scalars().first()
    assert denial is not None and denial.outcome == "DENIED"
    assert denial.details["required"] == ["admin.users.read"]


def test_sql_and_python_visibility_policies_agree(db):
    """The list filter (SQL) and the single-record check (Python) must give identical answers."""
    rows = db.execute(select(Transaction, LegalEntity).join(LegalEntity, LegalEntity.id == Transaction.client_id)).all()
    assert len(rows) > 20
    for username in USERS:
        user = db.execute(select(User).where(User.username == username)).scalar_one()
        actor = iam.build_actor(db, user, None)
        sql_visible = set(db.execute(policy.visible_ids(actor)).scalars())
        py_visible = {t.id for t, c in rows if policy.can_read(actor, t, c)}
        assert sql_visible == py_visible, username


def test_traders_are_desk_scoped(api):
    rates = api.get("o.mensah", "/api/v1/transactions", params={"page_size": 200}).json()["items"]
    assert rates and {t["desk_code"] for t in rates} == {"RATES-LDN"}
    comm = api.get("l.fischer", "/api/v1/transactions", params={"page_size": 200}).json()["items"]
    assert comm and all(t["desk_code"] == "COMM-LDN" for t in comm)
    # Direct access to another desk's record is indistinguishable from non-existence.
    r = api.get("l.fischer", f"/api/v1/transactions/{rates[0]['reference']}")
    assert r.status_code == 404


def test_information_barrier_hides_restricted_client(api):
    client = new_active_client(api, rm="p.sharma", restricted=True)
    ref = client["reference"]
    assert api.get("p.sharma", f"/api/v1/clients/{ref}").status_code == 200  # covering RM
    assert api.get("e.walsh", f"/api/v1/clients/{ref}").status_code == 200  # compliance
    for outsider in ("j.whitmore", "r.okafor", "a.novak"):
        assert api.get(outsider, f"/api/v1/clients/{ref}").status_code == 404
        listing = api.get(outsider, "/api/v1/clients", params={"q": client["legal_name"]}).json()
        assert listing["total"] == 0
        hits = api.get(outsider, "/api/v1/search", params={"q": client["legal_name"][:12]}).json()
        assert all(h["reference"] != ref for h in hits.get("client", []))
    txn = new_transaction(api, client["id"], owner="p.sharma", desk="RATES-LDN", product_family="RATES",
                          product_type="Interest rate swap")
    assert api.get("a.novak", f"/api/v1/transactions/{txn['reference']}").status_code == 404
    assert api.get("e.walsh", f"/api/v1/transactions/{txn['reference']}").status_code == 200


def test_rm_cannot_approve_own_client_kyc(api):
    r = api.post("j.whitmore", "/api/v1/clients", {"legal_name": "KYC Self Approval Test Ltd", "country_of_incorporation": "GB",
                                                   "industry_sector": "Retail", "client_type": "CORPORATE"})
    assert r.status_code == 201
    c = r.json()
    r = api.patch("j.whitmore", f"/api/v1/clients/{c['reference']}", {"expected_row_version": c["row_version"], "kyc_status": "APPROVED"})
    assert r.status_code == 403
    r = api.patch("e.walsh", f"/api/v1/clients/{c['reference']}", {"expected_row_version": c["row_version"], "status": "ACTIVE"})
    assert r.status_code == 422 and r.json()["code"] == "KYC_NOT_APPROVED"


def test_client_validation(api):
    base = {"legal_name": "Validation Test Ltd", "country_of_incorporation": "GB", "industry_sector": "Retail",
            "client_type": "CORPORATE"}
    assert api.post("j.whitmore", "/api/v1/clients", base | {"lei": "SYNT00NX000000000199"}).json()["code"] == "INVALID_LEI"
    assert api.post("j.whitmore", "/api/v1/clients", base | {"client_type": "ALIEN"}).status_code == 422
    assert api.post("j.whitmore", "/api/v1/clients", base | {"country_of_incorporation": "gbr"}).status_code == 422
    assert api.post("j.whitmore", "/api/v1/clients", base | {"legal_name": "Northmoor Utilities Group plc"}).json()["code"] == "DUPLICATE_CLIENT"


def test_role_assignment_enforces_sod(api):
    users = api.get("m.ellis", "/api/v1/admin/users").json()
    target = next(u for u in users if u["username"] == "o.mensah")
    r = api.put("m.ellis", f"/api/v1/admin/users/{target['id']}/roles", {"roles": ["TRADER", "RISK_OFFICER"]})
    assert r.status_code == 403 and r.json()["code"] == "SEGREGATION_OF_DUTIES"
    assert r.json()["conflicts"] == ["RISK_OFFICER and TRADER are incompatible"]
    me = next(u for u in users if u["username"] == "m.ellis")
    r = api.put("m.ellis", f"/api/v1/admin/users/{me['id']}/roles", {"roles": ["SYSTEM_ADMIN", "EXECUTIVE"]})
    assert r.status_code == 403 and r.json()["code"] == "SELF_ROLE_CHANGE"


def test_navigation_is_role_filtered(api):
    admin = {s["key"] for s in api.get("m.ellis", "/api/v1/navigation").json()["sections"]}
    assert admin == {"administration"}
    exec_ = {s["key"] for s in api.get("r.okafor", "/api/v1/navigation").json()["sections"]}
    assert "executive-dashboard" in exec_ and "administration" not in exec_
    trader = {s["key"] for s in api.get("l.fischer", "/api/v1/navigation").json()["sections"]}
    assert "trading-execution" in trader and "contract-management" not in trader


def test_every_user_sees_consistent_dashboard_and_list_counts(api):
    for username in ("r.okafor", "l.fischer", "j.whitmore"):
        dash = api.get(username, "/api/v1/dashboard/executive").json()
        live = api.get(username, "/api/v1/transactions", params={"stage": "LIVE", "page_size": 1}).json()["total"]
        assert dash["kpis"]["live_count"] == live, username
        stages = {s["stage"]: s["count"] for s in dash["pipeline_by_stage"]}
        total = api.get(username, "/api/v1/transactions", params={"page_size": 1}).json()["total"]
        assert sum(stages.values()) == total, username


def test_pairs_of_users_cannot_escalate_via_search(api):
    for a, b in itertools.permutations(["l.fischer", "o.mensah"], 2):
        own = api.get(a, "/api/v1/transactions", params={"page_size": 200}).json()["items"]
        refs = {t["reference"] for t in own}
        other = api.get(b, "/api/v1/transactions", params={"page_size": 200}).json()["items"]
        for t in other[:5]:
            hits = api.get(a, "/api/v1/search", params={"q": t["reference"]}).json().get("transaction", [])
            assert all(h["reference"] in refs for h in hits)

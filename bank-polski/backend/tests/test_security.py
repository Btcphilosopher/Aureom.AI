"""Sign-in, permissions, encryption, audit."""
import time
from decimal import Decimal as D

import pytest
from conftest import expect

from bankpolski.app import SERVICES
from bankpolski.seed import PASSWORD, STAFF, totp_secret
from bankpolski.shared import crypto
from bankpolski.shared.config import Settings

OPEN = {("POST", "/api/v1/identity/login"), ("POST", "/api/v1/identity/mfa/enrol"), ("GET", "/api/v1/identity/environment"), ("GET", "/api/v1/identity/development/code/{username}")}


def routes():
    for _, routers in SERVICES.values():
        for r in routers:
            for route in r.routes:
                for method in route.methods - {"HEAD"}:
                    yield method, "/api/v1" + route.path, route


def _permissions(route):
    return [d.call.permissions for d in route.dependant.dependencies if hasattr(d.call, "permissions")]


def test_every_route_checks_the_caller():
    missing = [(m, p) for m, p, r in routes() if not _permissions(r)]
    assert set(missing) == OPEN


def test_changes_need_a_named_permission():
    """Routes open to every signed-in user may only concern the user's own session and profile."""
    own = {"/api/v1/identity/step-up", "/api/v1/identity/logout", "/api/v1/identity/me/locale/{locale}", "/api/v1/identity/me/password", "/api/v1/identity/approvals/{request_id}/vote"}
    assert {p for m, p, r in routes() if m != "GET" and _permissions(r) and not _permissions(r)[0]} == own


def test_anonymous_requests_are_refused(http):
    for method, path, _ in routes():
        if (method, path) not in OPEN:
            url = path.replace("{", "").replace("}", "")
            assert http.request(method, url).status_code == 401, path


def test_customers_see_only_the_portal(api):
    c = api("klient")
    for path in ("/customers", "/accounts", "/payments", "/treasury/overview", "/accounting/balance-sheet", "/risk/limits", "/compliance/alerts", "/identity/users", "/core/journals", "/reporting/executive"):
        assert c.get(path).status_code == 403, path
    assert c.get("/portal/overview").status_code == 200


def test_customer_cannot_reach_another_customers_data(api, bank):
    c, other = api("klient", step_up=True), bank["other"]["id"]
    assert c.get(f"/portal/accounts/{other}/transactions").status_code == 404
    assert c.get(f"/portal/accounts/{other}/statement", params={"period_from": "2026-06-01", "period_to": "2026-06-10"}).status_code == 404
    r = c.post("/portal/transfers", json={"debtor_account_id": other, "creditor_name": "Odbiorca", "creditor_iban": bank["klara_account"]["number"], "amount": "1.00", "title": "test"})
    assert r.status_code == 404, r.text


@pytest.mark.parametrize("username, path, body", [
    ("advisor", "/accounting/adjustments", {}), ("dealer", "/lending/applications", {}), ("it.admin", "/accounting/adjustments", {}), ("accountant", "/treasury/deals", {}), ("auditor", "/customers/individuals", {}), ("payments.operator", "/identity/users", {}), ("credit.analyst", "/core/eod/run", {})])
def test_least_privilege(api, username, path, body):
    r = api(username, step_up=True).post(path, json=body)
    assert r.status_code == 403 and r.json()["code"] == "FORBIDDEN"


def test_auditor_can_change_nothing(user):
    writes = {"accounts.operate", "payments.create", "payments.approve", "lending.approve", "accounting.post", "accounting.approve", "treasury.deal", "customers.manage", "iam.manage", "system.operate", "compliance.approve"}
    assert not user("auditor").permissions & writes


def test_nobody_holds_both_sides_of_a_control(user):
    """Maker and checker permissions of the same process are never combined in one seeded role holder below board level."""
    pairs = [("iam.manage", "iam.approve"), ("treasury.deal", "treasury.approve"), ("lending.originate", "lending.approve"), ("invest.trade", "invest.approve"), ("accounting.post", "accounting.approve"), ("corporate.operate", "corporate.approve"), ("payments.create", "payments.approve")]
    for username, *_ in STAFF:
        p = user(username).permissions
        for a, b in pairs:
            assert not {a, b} <= p, (username, a, b)


def test_login_needs_password_and_second_factor(http):
    def login(**kw):
        return http.post("/api/v1/identity/login", json={"username": "risk.analyst", "password": PASSWORD, **kw})
    assert login(password="Wrong-Password-1", code="000000").status_code == 401
    r = login()
    assert not r.json().get("token")  # a correct password alone does not open a session
    code = crypto.totp_at(totp_secret("risk.analyst"), int(time.time()) // 30)
    r = login(code=code)
    assert r.status_code == 200 and r.json()["token"]
    assert login(code=code).status_code == 401  # the same code does not work twice
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    assert http.get("/api/v1/identity/me", headers=headers).json()["username"] == "risk.analyst"
    http.post("/api/v1/identity/logout", headers=headers)
    assert http.get("/api/v1/identity/me", headers=headers).status_code == 401


def test_lockout(http):
    for _ in range(5):
        http.post("/api/v1/identity/login", json={"username": "invest.analyst", "password": "Wrong-Password-1", "code": "000000"})
    r = http.post("/api/v1/identity/login", json={"username": "invest.analyst", "password": PASSWORD, "code": crypto.totp_at(totp_secret("invest.analyst"), int(time.time()) // 30)})
    assert r.status_code in (423, 429)


def test_sensitive_operations_need_a_fresh_code(api):
    r = api("payments.supervisor").post("/identity/approvals/1/vote", json={"decision": "APPROVE"})
    assert r.status_code == 403 and r.json()["code"] == "STEP_UP_REQUIRED"


def test_role_conflicts(tx, user):
    from bankpolski.services.identity.service import CONFLICTING_ROLES, set_roles_request
    for pair in CONFLICTING_ROLES:
        with expect("ROLE_CONFLICT"), tx("it.admin") as db:
            set_roles_request(db, user("dealer").user_id, list(pair))


def test_personal_data_is_encrypted_at_rest(tx, bank):
    with tx() as db:
        columns = [r["column_name"] for r in db.all("SELECT column_name FROM information_schema.columns WHERE table_schema='crm' AND table_name='individuals' AND data_type='bytea'")]
        assert any("pesel" in c for c in columns)
        row = db.one(f"SELECT {columns[0]} AS v FROM crm.individuals WHERE customer_id=%s", (bank["klara"],))
    assert bytes(row["v"])[0] == 1 and not bytes(row["v"]).isdigit()
    secret = crypto.encrypt("44051401359", "crm.pesel")
    assert crypto.decrypt(secret, "crm.pesel") == "44051401359" and crypto.encrypt("44051401359", "crm.pesel") != secret
    with pytest.raises(Exception):  # noqa: B017 - a ciphertext moved to another field must not open
        crypto.decrypt(secret, "crm.id_document")


def test_identity_numbers_are_masked_and_revealing_them_is_audited(api, tx, bank):
    path = f"/customers/{bank['klara']}"

    def views():
        with tx() as db:
            return db.val("SELECT count(*) FROM audit.records WHERE action='customer.identity_viewed' AND entity_id=%s", (str(bank["klara"]),))
    before = views()
    assert api("advisor").get(path).json()["individual"]["pesel"].startswith("•••") and views() == before
    assert api("advisor").get(path, params={"reveal": True}).json()["individual"]["pesel"].isdigit() and views() == before + 1
    assert api("credit.analyst").get(path, params={"reveal": True}).status_code == 403


def test_production_refuses_development_settings(monkeypatch):
    monkeypatch.delenv("BP_DATABASE_URL")
    with pytest.raises(ValueError) as err:
        Settings(env="production")
    for part in ("encryption keys", "database password", "payment rails", "market data", "CORS"):
        assert part in str(err.value)


def test_synthetic_data_is_refused_in_production(monkeypatch):
    from bankpolski import seed
    monkeypatch.setattr(seed, "settings", lambda: type("S", (), {"is_production": True}))
    with pytest.raises(RuntimeError):
        seed.seed("test")


def test_errors_are_bilingual_and_do_not_leak(api):
    c = api("klient")
    pl, en = (c.get("/portal/accounts/1/transactions", headers={"Accept-Language": x}).json() for x in ("pl", "en"))
    assert pl["code"] == en["code"] == "NOT_FOUND" and pl["message"] != en["message"] and pl["request_id"]
    r = api("advisor").get("/customers", params={"q": "'; DROP TABLE crm.customers; --"})
    assert r.status_code == 200 and r.json()["total"] == 0


def test_money_requests_need_an_idempotency_key(http, api, bank):
    c = api("klient", step_up=True)
    r = c.post("/portal/transfers", json={"debtor_account_id": bank["klara_account"]["id"], "creditor_name": "Odbiorca", "creditor_iban": bank["other"]["number"], "amount": "1.00", "title": "test"}, headers={"Idempotency-Key": ""})
    assert r.status_code == 400 and r.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_transfer_through_the_api(api, bank):
    c = api("klient", step_up=True)
    body = {"debtor_account_id": bank["klara_account"]["id"], "creditor_name": "Odbiorca", "creditor_iban": bank["other"]["number"], "amount": "12.34", "title": "Obiad"}
    a, b = c.post("/portal/transfers", json=body, key="same-key-0001"), c.post("/portal/transfers", json=body, key="same-key-0001")
    assert a.status_code == 201 and a.json()["id"] == b.json()["id"] and D(a.json()["amount"]) == D("12.34") and isinstance(a.json()["amount"], str)

"""Sign-in, roles and the wall between organisations."""

from __future__ import annotations

import base64
import time

import pytest
from fastapi.testclient import TestClient

from genii_energy.api import auth
from genii_energy.api.deps import Throttle
from genii_energy.security import crypto
from tests.conftest import PASSWORD, Person


@pytest.fixture(autouse=True)
def fresh_throttle(monkeypatch):
    monkeypatch.setattr(auth, "ATTEMPTS", Throttle(1000, 60))


def test_nothing_without_a_session(app):
    p = Person(app, "x@example.org")
    open_paths = {"/api/health", "/api/auth/status", "/api/auth/setup", "/api/auth/login", "/api/auth/logout"}
    spec = app.openapi()["paths"]
    checked = 0
    for path, methods in spec.items():
        for method in methods:
            if path in open_paths:
                continue
            url = path.replace("{form}", "pdf").replace("{key}", "elexon")
            for name in ("model_id", "run_id", "user_id", "report_id", "record_id", "scenario_id", "conversation_id", "series_id", "document_id", "demo_id"):
                url = url.replace("{" + name + "}", "0" * 32)
            r = p.http.request(method.upper(), url)
            assert r.status_code == 401, (method, path, r.status_code)
            checked += 1
    assert checked > 60


def test_setup_works_once(admin, app):
    r = Person(app, "eve@example.org").post("/auth/setup", json={"organisation": "Other", "name": "Eve", "email": "eve@example.org", "password": PASSWORD})
    assert r.status_code == 409


def test_production_is_set_up_on_the_server(config, tmp_path):
    from genii_energy.api.app import create_app

    app = create_app(config.model_copy(update={"env": "production", "secret_key": crypto.Fernet.generate_key().decode()}))
    r = Person(app, "a@example.org").post("/auth/setup", json={"organisation": "O", "name": "A", "email": "a@example.org", "password": PASSWORD})
    assert r.status_code == 403
    app.state.db.engine.dispose()


def test_production_needs_a_key(config):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        config.model_copy(update={"env": "production"}).key()


def test_wrong_passwords_lock_the_account(admin, app):
    p = Person(app, admin.email, "not the password at all")
    for _ in range(auth.LOCK_AFTER):
        assert p.login().status_code == 401
    p.password = PASSWORD
    assert p.login().status_code == 429
    assert admin.get("/audit").json()[0]["action"] == "account.locked"


def test_unknown_and_wrong_look_the_same(admin, app):
    a, b = Person(app, "nobody@example.org").login(), Person(app, admin.email, "wrong wrong wrong").login()
    assert (a.status_code, a.json()) == (b.status_code, b.json())


@pytest.mark.parametrize("password", ["short", "aaaaaaaaaaaaaaaa", "ada and a long phrase"])
def test_weak_passwords(app, password):
    r = Person(app, "ada@example.org").post("/auth/setup", json={"organisation": "O", "name": "A", "email": "ada@example.org", "password": password})
    assert r.status_code == 422


def test_second_factor(admin, app):
    secret = admin.post("/auth/mfa/setup").json()["secret"]
    key = base64.b32decode(secret)
    code = lambda shift=0: crypto.hotp(key, int(time.time() // 30) + shift)  # noqa: E731
    assert admin.post("/auth/mfa/confirm", json={"code": "000000"}).status_code in (401,)
    assert admin.post("/auth/mfa/confirm", json={"code": code()}).status_code == 200
    assert admin.get("/models").status_code == 200

    other = Person(app, admin.email)
    assert other.login().json()["next"] == "mfa"
    r = other.get("/models")
    assert (r.status_code, r.json()["detail"]["code"]) == (401, "mfa")
    assert other.post("/auth/mfa", json={"code": code()}).status_code == 401, "a code works once"
    assert other.post("/auth/mfa", json={"code": code(1)}).status_code == 200
    assert other.get("/models").status_code == 200


def test_rfc_6238_vectors():
    key = b"12345678901234567890"
    for at, expected in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"), (2000000000, "69279037")):
        assert crypto.hotp(key, at // 30, digits=8) == expected


def test_organisation_can_require_a_second_factor(admin, join):
    p = join("engineer")
    assert admin.patch("/organisation", json={"require_mfa": True}).status_code == 200
    r = p.get("/models")
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "mfa_setup")


def test_bearer_token_for_scripts(admin, app):
    token = Person(app, admin.email).login(token=True).json()["token"]
    fresh = Person(app, "script@example.org")
    assert fresh.get("/models", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert fresh.get("/models", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_other_sites_cannot_use_the_cookie(admin):
    r = admin.post("/models", json={}, headers={"Origin": "https://evil.example"})
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "origin")
    assert admin.post("/models", json={}, headers={"Origin": "http://testserver"}).status_code == 201


def test_roles(admin, join, model_id):
    viewer, engineer, reviewer = join("viewer"), join("engineer"), join("reviewer")
    change = {"base_version": 1, "operations": [{"op": "add", "kind": "bus", "values": {"name": "New", "v_nom_kv": 33}}]}
    assert viewer.get(f"/models/{model_id}").status_code == 200
    for call in (
        lambda p: p.post(f"/models/{model_id}/operations", json=change), lambda p: p.post("/runs", json={"study": "carbon.pathway"}), lambda p: p.post("/conversations", json={}), lambda p: p.post("/demonstrations"),
        lambda p: p.post("/emission-factors", json={"key": "x_y", "name": "X", "scope": 1, "value": 1, "unit": "kg", "source": "somewhere"}),
    ):  # fmt: skip
        assert call(viewer).status_code == 403
    assert engineer.post(f"/models/{model_id}/operations", json=change).status_code == 200
    review = {"version": 2, "level": "validated", "decision": "approved", "comment": "ok"}
    assert engineer.post(f"/models/{model_id}/reviews", json=review).status_code == 403
    for p in (viewer, engineer, reviewer):
        assert p.get("/audit").status_code == p.get("/members").status_code == p.patch("/connectors/elexon", json={"enabled": True}).status_code == 403


def test_last_administrator_stays(admin):
    me = admin.get("/auth/status").json()["me"]["user"]["id"]
    assert admin.delete(f"/members/{me}").status_code == 409
    assert admin.patch(f"/members/{me}", json={"role": "viewer"}).status_code == 409


def test_removed_member_is_signed_out(admin, join):
    p = join("engineer")
    assert admin.delete(f"/members/{p.id}").status_code == 200
    assert p.get("/models").status_code == 401


def test_organisations_cannot_see_each_other(admin, app, join, model_id):
    """Every address that takes an identifier behaves as if the object of another organisation did not exist."""
    run = admin.post("/runs", json={"study": "grid.power_flow", "model_id": model_id}).json()["id"]
    series = admin.post(f"/runs/{admin.post('/runs', json={'study': 'demand.long_term'}).json()['id']}/series").json()
    report = admin.post("/reports", json={"title": "R", "run_ids": [run]}).json()["id"]
    talk = admin.post("/conversations", json={"model_id": model_id}).json()["id"]
    scenario = admin.post("/scenarios", json={"model_id": model_id, "name": "S", "study": "grid.power_flow"}).json()["id"]
    document = admin.post("/documents", files={"file": ("a.txt", b"secret")}).json()["id"]
    member = admin.get("/auth/status").json()["me"]["user"]["id"]
    made = admin.post("/series/import", files={"file": ("a.csv", "t,v\n2026-01-01T00:00Z,1\n")}, data={"time": "t", "value": "v", "name": "N", "quantity": "demand", "unit": "MW", "source": "mine"}).json()["id"]
    assert isinstance(series, dict)

    second = admin.post("/organisations", json={"name": "South Energy"}).json()["id"]
    assert admin.post("/auth/organisation", json={"organisation_id": second}).status_code == 200
    ids = {"model_id": model_id, "run_id": run, "report_id": report, "conversation_id": talk, "scenario_id": scenario, "document_id": document, "series_id": made, "user_id": "0" * 32, "record_id": "0" * 32, "demo_id": "0" * 32}
    bodies = {
        "operations": {"base_version": 1, "operations": [{"op": "remove", "id": "x"}]}, "restore": {"version": 1}, "reviews": {"version": 1, "level": "validated", "decision": "approved", "comment": "x"},
        "maintenance": {"component_id": "x", "kind": "service", "description": "x"}, "{record_id}": {"state": "done"}, "messages": {"text": "hello"}, "draft": {"kind": "bus", "values": {}}, "{user_id}": {"role": "viewer"},
    }  # fmt: skip
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if "{" not in path or "{key}" in path:
            continue
        for method in methods:
            url = path.replace("{form}", "pdf")
            for k, v in ids.items():
                url = url.replace("{" + k + "}", v)
            query = {"old": 1, "new": 1} if path.endswith("/compare") else None
            r = admin.http.request(method.upper(), url, json=bodies.get(path.rsplit("/", 1)[1], {}) if method in ("post", "patch") else None, params=query)
            assert r.status_code == 404, (method, path, r.status_code, r.text[:200])
            checked += 1
    assert checked >= 30
    for path in ("/models", "/runs", "/reports", "/series", "/documents", "/scenarios", "/conversations"):
        assert admin.get(path).json() == [], path
    assert admin.get(f"/control-centre/simulation?model_id={model_id}").status_code == 404
    assert admin.post("/runs", json={"study": "grid.power_flow", "model_id": model_id}).status_code == 404
    assert admin.post("/reports", json={"title": "R", "run_ids": [run]}).status_code == 404
    assert admin.get(f"/runs/compare?ids={run}").status_code == 404
    assert member not in [m["id"] for m in admin.get("/members").json() if m["role"] != "admin"]


def test_conversations_are_personal(admin, join):
    talk = admin.post("/conversations", json={}).json()["id"]
    p = join("engineer")
    assert p.get(f"/conversations/{talk}/messages").status_code == 404
    assert p.get("/conversations").json() == []


def test_shared_account_keeps_its_password(admin, join, app):
    """An administrator of one organisation must not get into another through somebody they share."""
    p = join("engineer", "both@example.org")
    second = admin.post("/organisations", json={"name": "South"}).json()["id"]
    admin.post("/auth/organisation", json={"organisation_id": second})
    assert admin.post("/members", json={"email": p.email, "name": "B", "role": "viewer"}).json()["temporary_password"] is None
    assert admin.patch(f"/members/{p.id}", json={"reset_password": True}).status_code == 403


def test_headers(admin):
    h = admin.get("/models").headers
    assert h["x-content-type-options"] == "nosniff" and "frame-ancestors 'none'" in h["content-security-policy"] and h["cache-control"] == "no-store"


def test_audit_chain(admin, app, model_id):
    assert admin.get("/audit/verify").json() == {"records": 2, "intact": True, "first_broken": None}
    from sqlalchemy import text

    with app.state.db.session() as s:
        s.execute(text("UPDATE audit_records SET actor = 'Mallory' WHERE number = 1"))
    assert admin.get("/audit/verify").json()["first_broken"] == 1


def test_a_monitor_may_ask_for_the_headers_only(app):
    with TestClient(app) as c:
        assert c.head("/api/health").status_code == 200 and c.head("/api/health").content == b""
        assert c.head("/api/models").status_code in (401, 404, 405)

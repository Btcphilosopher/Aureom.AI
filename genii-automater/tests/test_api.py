"""The HTTP interface as a client sees it."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url
from starlette.websockets import WebSocketDisconnect

from genii_automater.api.app import create_app
from genii_automater.config import Settings
from genii_automater.core.errors import Conflict
from genii_automater.storage.database import Database
from genii_automater.storage.models import Base

PASSWORD = "correct horse battery"
HOOK = {"x-genii": "1"}


class Api:
    """A signed-in client for one person."""

    def __init__(self, http: TestClient, **headers: str) -> None:
        self.http, self.headers = http, headers

    def __call__(self, method: str, path: str, expect: int = 200, **kw: Any) -> Any:
        r = self.http.request(method, f"/api/v1{path}", headers=self.headers, **kw)
        assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text[:800]}"
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else r

    def until(self, execution_id: str, done: Callable[[dict[str, Any]], bool], seconds: float = 30) -> dict[str, Any]:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            ex = self("GET", f"/executions/{execution_id}")
            if done(ex):
                return dict(ex)
            time.sleep(0.05)
        raise AssertionError(f"still {ex['state']}: {ex['error']}")

    def finished(self, execution_id: str) -> dict[str, Any]:
        return self.until(
            execution_id,
            lambda e: (
                e["state"] in ("completed", "failed", "rejected", "cancelled", "waiting_approval", "waiting_input")
            ),
        )


@pytest.fixture
def server(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(home=tmp_path / "home", _env_file=None, llm_provider="none", scheduler_seconds=0.2)  # type: ignore[call-arg]
    with TestClient(create_app(settings)) as http:
        yield http


@pytest.fixture
def admin(server: TestClient) -> Api:
    body = {"organisation": "Aster & Vale", "name": "Ada Byron", "email": "ada@example.test", "password": PASSWORD}
    code = server.app.state.auth.setup_code  # type: ignore[attr-defined]
    assert server.post("/api/v1/auth/setup", json={**body, "code": "guess"}).status_code == 403
    r = server.post("/api/v1/auth/setup", json={**body, "code": code})
    assert r.status_code == 200, r.text
    assert "HttpOnly" in r.headers["set-cookie"] and "samesite=strict" in r.headers["set-cookie"].lower()
    assert server.post("/api/v1/auth/setup", json={**body, "code": code}).status_code == 403
    return Api(server, **HOOK)


def key_for(server: TestClient, admin: Api, role: str, scopes: list[str] | None = None) -> Api:
    email = f"{role}@example.test"
    admin("POST", "/users", 201, json={"email": email, "name": role.title(), "role": role, "password": PASSWORD})
    auth = server.app.state.auth  # type: ignore[attr-defined]
    who = auth.identify(auth.sign_in(email, PASSWORD, "test"))
    return Api(server, authorization=f"Bearer {auth.create_key(who, 'test', scopes, None)['token']}")


LIST = {
    "name": "List files", "inputs": [{"name": "folder", "label": "Folder", "type": "folder"}],
    "nodes": [{"id": "look", "type": "files.list", "name": "Look", "params": {"folder": "{{ inputs.folder }}"}}], "edges": [],
    "outputs": {"count": "{{ steps.look.count }}"},
    "completion": [{"description": "files were found", "check": {"left": "{{ steps.look.count }}", "op": "gt", "right": 0}}],
}  # fmt: skip


def test_signing_in_and_out(server: TestClient, admin: Api) -> None:
    assert admin("GET", "/auth/me")["organisation"] == "Aster & Vale"
    assert (
        server.post("/api/v1/auth/keys", json={"label": "x"}).status_code == 403
    )  # a cookie alone cannot change anything
    admin("POST", "/auth/logout")
    admin("GET", "/auth/me", 401)
    for _ in range(7):  # one wrong setup code from this address has been counted already
        assert (
            server.post("/api/v1/auth/login", json={"email": "ada@example.test", "password": "wrong"}).status_code
            == 401
        )
    r = server.post("/api/v1/auth/login", json={"email": "ada@example.test", "password": PASSWORD})
    assert r.status_code == 429  # even the right password has to wait now


def test_everything_but_health_needs_a_sign_in(server: TestClient) -> None:
    assert server.get("/api/v1/health").json()["status"] == "ok"
    open_paths = {
        "/api/v1/health",
        "/api/v1/auth/status",
        "/api/v1/auth/setup",
        "/api/v1/auth/login",
        "/api/v1/hooks/{automation_id}/{token}",
    }
    spec = server.get("/api/openapi.json").json()
    checked = 0
    for path, methods in spec["paths"].items():
        for method in methods:
            if path not in open_paths:
                url = path.replace("{version}", "1").replace("{", "").replace("}", "")
                assert server.request(method, url).status_code == 401, (method, path)
                checked += 1
    assert checked > 60


def test_the_specified_interface_exists(server: TestClient) -> None:
    paths = server.get("/api/openapi.json").json()["paths"]
    wanted = """POST automations; GET automations; GET automations/{automation_id}; POST automations/{automation_id}/run; POST automations/{automation_id}/pause;
        POST automations/{automation_id}/resume; POST automations/{automation_id}/cancel; POST forms/analyse; POST forms/populate; POST documents/extract;
        POST workflows/validate; POST workflows/execute; GET executions; GET executions/{execution_id}; GET approvals; POST approvals/{approval_id}/approve;
        POST approvals/{approval_id}/reject; GET connectors; POST connectors; GET health"""
    for item in wanted.split(";"):
        method, path = item.split()
        assert method.lower() in paths[f"/api/v1/{path}"], item


def test_upload_plan_approve_run_and_download(admin: Api, sample_dir: Path) -> None:
    files = [("files", (f.name, f.read_bytes())) for f in sorted((sample_dir / "invoices").iterdir())]
    saved = admin("POST", "/files", 201, files=files, data={"folder": "november"})["files"]
    assert len(saved) == 8 and saved[0].startswith("files/november/")
    plan = admin(
        "POST",
        "/plan",
        json={
            "instruction": "extract every invoice from this folder and produce an Excel summary",
            "files": ["november"],
        },
    )
    assert plan["permission_level"] == 2 and admin("GET", "/automations") == []
    made = admin("POST", "/automations", 201, json={"instruction": plan["instruction"], "files": ["november"]})
    admin("POST", f"/automations/{made['id']}/run", 409, json={})
    admin("POST", f"/automations/{made['id']}/plan/approve")
    ex = admin("POST", f"/automations/{made['id']}/run", 202, json={})
    ex = admin.finished(ex["id"])
    assert ex["state"] == "completed", ex["error"]
    r = admin("GET", "/files/content", params={"path": ex["outputs"]["workbook"]})
    assert r.content[:2] == b"PK" and r.headers["content-disposition"].startswith("attachment")
    pdf = next(p for p in ex["outputs"]["reports"] if p.endswith(".pdf"))
    r = admin("GET", "/files/content", params={"path": pdf, "inline": True})
    assert (
        r.headers["content-type"] == "application/pdf"
        and r.headers["content-disposition"].startswith("inline")
        and "sandbox" in r.headers["content-security-policy"]
    )
    seen = admin("GET", "/overview")
    assert seen["completed"] == 1 and seen["documents"] == 8 and seen["minutes_saved"] > 0
    assert admin("GET", "/audit/verify")["intact"]
    assert any(e["action"] == "execution.completed" for e in admin("GET", f"/executions/{ex['id']}/audit"))


def test_form_and_document_endpoints(admin: Api, sample_dir: Path) -> None:
    names = ("company.xlsx", "supplier-form.pdf", "invoices/brackwell-1042.pdf")
    found = [f for n in names for f in [sample_dir / n] if f.exists()] or []
    invoice = sorted((sample_dir / "invoices").glob("*.pdf"))[0]
    admin("POST", "/files", 201, files=[("files", (f.name, f.read_bytes())) for f in {*found, invoice}])
    form = admin("POST", "/forms/analyse", json={"file": "supplier-form.pdf"})
    assert form["fields"] > 10 and form["required"] > 3
    out = admin("POST", "/forms/populate", json={"form": "supplier-form.pdf", "sources": ["company.xlsx"]})
    assert out["file"].endswith(".pdf") and all(c["ok"] for c in out["checks"]) and out["review"][0]["source"]
    doc = admin("POST", "/documents/extract", json={"file": invoice.name})
    assert doc["type"] == "invoice" and doc["invoice"]["gross_amount"]
    one = admin(
        "POST",
        "/documents/extract",
        json={"file": invoice.name, "fields": [{"name": "total", "labels": ["Total"], "type": "amount"}]},
    )
    assert "total" in one["values"]
    assert "direct.form.fill" in [e["action"] for e in admin("GET", "/audit")]
    admin("POST", "/forms/analyse", 403, json={"file": "../../../../etc/passwd"})
    assert (
        admin("POST", "/documents/extract", 422, json={"file": invoice.name, "fields": [{"x": 1}]})["error"]["code"]
        == "validation_failed"
    )


def test_workflows_are_validated_executed_paused_and_cancelled(admin: Api) -> None:
    bad = {**LIST, "nodes": [{"id": "x", "type": "no.such"}]}
    assert not admin("POST", "/workflows/validate", json={"definition": bad})["ok"]
    assert admin("POST", "/workflows/execute", 422, json={"definition": bad})["error"]["detail"]["problems"]
    assert admin("POST", "/workflows/validate", json={"definition": LIST})["ok"]
    admin("POST", "/files", 201, files=[("files", ("a.txt", b"hello"))], data={"folder": "in"})
    ex = admin("POST", "/workflows/execute", 202, json={"definition": LIST, "inputs": {"folder": "in"}})
    assert admin.finished(ex["id"])["outputs"] == {"count": 1}

    ask = {**LIST, "name": "Ask", "inputs": [], "nodes": [{"id": "ok", "type": "approval", "params": {"title": "Go on?"}}], "outputs": {}, "completion": [{"description": "asked", "check": {"left": 1, "op": "eq", "right": 1}}]}  # fmt: skip
    ex = admin("POST", "/workflows/execute", 202, json={"definition": ask})
    assert admin.finished(ex["id"])["state"] == "waiting_approval"
    aid = ex["automation_id"]
    assert admin("POST", f"/automations/{aid}/pause")[0]["state"] == "paused"
    assert admin("POST", f"/automations/{aid}/resume")[0]["state"] in ("pending", "running", "waiting_approval")
    admin.until(ex["id"], lambda e: e["state"] == "waiting_approval")
    assert admin("POST", f"/automations/{aid}/cancel", json={"reason": "not needed"})[0]["state"] == "cancelled"
    admin("POST", f"/automations/{aid}/cancel", 409, json={})
    assert admin("GET", "/approvals") == []


def test_versions_and_simultaneous_editing(admin: Api) -> None:
    made = admin("POST", "/automations", 201, json={"definition": LIST})
    after = admin(
        "PATCH",
        f"/automations/{made['id']}",
        json={"definition": {**LIST, "name": "Renamed"}, "base_version": 1, "note": "new name"},
    )
    assert after["version"] == 2 and after["name"] == "Renamed"
    admin("PATCH", f"/automations/{made['id']}", 409, json={"definition": LIST, "base_version": 1})
    assert admin("POST", f"/automations/{made['id']}/versions/1/restore")["version"] == 3
    assert [v["version"] for v in admin("GET", f"/automations/{made['id']}/versions")] == [3, 2, 1]


def test_roles_through_the_interface(server: TestClient, admin: Api) -> None:
    made = admin("POST", "/automations", 201, json={"definition": LIST})
    viewer = key_for(server, admin, "viewer")
    assert len(viewer("GET", "/automations")) == 1
    viewer("POST", "/automations", 403, json={"definition": LIST})
    viewer("POST", f"/automations/{made['id']}/run", 403, json={})
    viewer("POST", "/files", 403, files=[("files", ("a.txt", b"x"))])
    operator = key_for(server, admin, "operator")
    for method, path, body in [("GET", "/users", None), ("GET", "/secrets", None), ("POST", "/secrets", {"name": "a", "value": "b"}), ("GET", "/audit", None),
                               ("POST", "/connectors", {"name": "x", "kind": "webhook", "config": {}})]:  # fmt: skip
        operator(method, path, 403, **({"json": body} if body else {}))
    narrow = key_for(server, admin, "approver", scopes=["files:read"])
    narrow("GET", "/files")
    narrow("GET", "/audit", 403)
    narrow("POST", "/auth/keys", 403, json={"label": "wider", "scopes": ["approvals:decide"]})
    assert narrow("POST", "/auth/keys", 201, json={"label": "same"})["scopes"] == [
        "files:read"
    ]  # a narrow key cannot make a wide one


def test_a_disabled_account_is_locked_out_at_once(server: TestClient, admin: Api) -> None:
    operator = key_for(server, admin, "operator")
    ident = operator("GET", "/auth/me")["user_id"]
    admin("PATCH", f"/users/{ident}", json={"disabled": True})
    operator("GET", "/auth/me", 401)
    me = admin("GET", "/auth/me")["user_id"]
    admin("PATCH", f"/users/{me}", 409, json={"role": "viewer"})  # the last administrator stays


def test_secrets_are_never_returned(admin: Api) -> None:
    admin("POST", "/secrets", 204, json={"name": "crm", "value": "tok-918273"})
    assert "tok-918273" not in str(admin("GET", "/secrets")) and admin("GET", "/secrets")[0]["name"] == "crm"
    config = {
        "base_url": "https://crm.invalid",
        "auth": {"type": "bearer", "token": "secret://crm"},
        "operations": {"ping": {"method": "GET", "path": "/"}},
    }
    made = admin("POST", "/connectors", 201, json={"name": "crm", "kind": "rest", "config": config})
    assert made["status"] == "failed" and "tok-918273" not in str(made)
    admin(
        "POST",
        "/connectors",
        422,
        json={"name": "crm2", "kind": "rest", "config": {**config, "auth": {"type": "bearer", "token": "tok-918273"}}},
    )
    assert "tok-918273" not in str(admin("GET", "/audit"))


def test_webhooks_start_runs(server: TestClient, admin: Api) -> None:
    hook = {
        **LIST, "name": "Hook", "inputs": [], "trigger": {"kind": "webhook"}, "nodes": [{"id": "say", "type": "complete", "params": {"summary": "{{ trigger.value.order }}"}}],
        "outputs": {"order": "{{ steps.say.summary }}"}, "completion": [{"description": "named", "check": {"left": "{{ steps.say.summary }}", "op": "not_empty"}}],
    }  # fmt: skip
    made = admin("POST", "/automations", 201, json={"definition": hook})
    url = admin("GET", f"/automations/{made['id']}/webhook")["url"].removeprefix("http://testserver")
    r = server.post(url, json={"order": "SO-17"})
    assert r.status_code == 202, r.text
    assert admin.finished(r.json()["execution_id"])["outputs"] == {"order": "SO-17"}
    assert server.post(url[:-1] + ("0" if url[-1] != "0" else "1"), json={}).status_code == 404
    assert server.post(url, content=b"not json").status_code == 422


def test_live_updates(server: TestClient, admin: Api) -> None:
    ask = {**LIST, "name": "Ask", "inputs": [], "nodes": [{"id": "ok", "type": "approval", "params": {"title": "Go on?"}}], "outputs": {}, "completion": [{"description": "asked", "check": {"left": 1, "op": "eq", "right": 1}}]}  # fmt: skip
    with server.websocket_connect("/api/v1/events", headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "ready"
        ex = admin("POST", "/workflows/execute", 202, json={"definition": ask})
        seen = []
        while not any(e["type"] == "approval" for e in seen):
            seen.append(ws.receive_json())
        assert seen[-1]["execution_id"] == ex["id"]
    for headers in ({"origin": "https://elsewhere.example"}, {}):  # another site, or no origin at all, with our cookie
        with pytest.raises(WebSocketDisconnect), server.websocket_connect("/api/v1/events", headers=headers) as ws:
            ws.receive_json()


def test_scheduled_runs_start_by_themselves(admin: Api, server: TestClient) -> None:
    from datetime import timedelta

    from sqlalchemy import update

    from genii_automater.storage.models import Automation, utcnow

    admin("POST", "/files", 201, files=[("files", ("a.txt", b"hello"))], data={"folder": "in"})
    made = admin(
        "POST",
        "/automations",
        201,
        json={
            "definition": {**LIST, "schedule": {"cron": "0 9 * * *", "timezone": "Europe/London"}},
            "default_inputs": {"folder": "in"},
        },
    )
    assert made["next_run_at"]
    with server.app.state.rt.db.session() as s:  # type: ignore[attr-defined]
        s.execute(update(Automation).values(next_run_at=utcnow() - timedelta(seconds=1)))
    end = time.monotonic() + 15
    while not (runs := admin("GET", "/executions")) and time.monotonic() < end:
        time.sleep(0.05)
    assert runs[0]["trigger"] == "schedule" and admin.finished(runs[0]["id"])["state"] == "completed"


def test_process_endpoints(admin: Api) -> None:
    rows = ["Case,Activity,Application,Start,End"]
    for c in range(6):
        rows += [
            f"{c},Open invoice,Outlook,2027-01-{c + 4:02d}T09:00,2027-01-{c + 4:02d}T09:05",
            f"{c},Type invoice,Excel,2027-01-{c + 4:02d}T09:05,2027-01-{c + 4:02d}T09:20",
        ]
    out = admin("POST", "/process/log", files={"file": ("log.csv", "\n".join(rows))})
    assert out["patterns"][0]["cases"] == 6 and out["recommendations"][0]["kind"] == "automate"
    given = admin(
        "POST", "/process/consents", 201, json={"purpose": "Find retyping", "applications": ["Excel"], "days": 5}
    )
    assert admin("DELETE", f"/process/consents/{given['id']}") == {"events_deleted": 0}


def test_the_control_centre_is_served(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>GENII</title>")
    (dist / "assets" / "app-1a2b.js").write_text("1")
    (tmp_path / "private.txt").write_text("private")
    settings = Settings(home=tmp_path / "home", _env_file=None, llm_provider="none", frontend_dir=dist)  # type: ignore[call-arg]
    with TestClient(create_app(settings)) as http:
        assert "GENII" in http.get("/approvals").text  # pages of the interface are addresses too
        assert "immutable" in http.get("/assets/app-1a2b.js").headers["cache-control"]
        assert "private" not in http.get("/..%2fprivate.txt").text
        assert "frame-ancestors 'none'" in http.get("/").headers["content-security-policy"]
        r = http.get("/api/v1/nothing")
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=pytest.mark.postgres)])
def empty_database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    if request.param == "sqlite":
        db = Database(f"sqlite:///{tmp_path / 'm.db'}")
        yield db
        db.dispose()
        return
    base = os.environ.get("GENII_TEST_POSTGRES_URL")
    if not base:
        pytest.skip("GENII_TEST_POSTGRES_URL is not set")
    name = f"genii_migrate_{os.getpid()}"
    server = create_engine(base, isolation_level="AUTOCOMMIT")
    with server.connect() as c:
        c.exec_driver_sql(f"create database {name}")
    db = Database(str(make_url(base).set(database=name).render_as_string(hide_password=False)))
    yield db
    db.dispose()
    with server.connect() as c:
        c.exec_driver_sql(f"drop database {name}")
    server.dispose()


def test_migrations_produce_the_same_schema(empty_database: Database) -> None:
    db = empty_database
    with pytest.raises(Conflict, match="migrate"):
        db.migrate(automatic=False)
    assert db.migrate() == db.migrate(automatic=False)
    with db.engine.connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []

"""Connectors against real local services, and the office suites against a simulated API server."""

from __future__ import annotations

import base64
import json
import os
import socket
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from genii_automater.connectors.base import CallContext
from genii_automater.connectors.databases import statement_level
from genii_automater.connectors.google_workspace import GoogleWorkspaceConnector
from genii_automater.connectors.microsoft365 import Microsoft365Connector
from genii_automater.connectors.registry import KINDS, ConnectorRegistry
from genii_automater.core.errors import (
    GeniiError,
    NotConfigured,
    OutcomeUnknown,
    PermissionDenied,
    TransientError,
    ValidationFailed,
)
from genii_automater.security.permissions import Level
from genii_automater.testenv.app import TestEnvironment
from genii_automater.workflows.builder import Builder

from .conftest import Office

LOCAL = {"allowed_private_hosts": ["127.0.0.1", "localhost"]}


@pytest.fixture
def local(tmp_path: Path) -> Iterator[Office]:
    yield Office(tmp_path / "home", **LOCAL)


def ctx(o: Office) -> CallContext:
    return CallContext(o.workspace, o.workspace.run_dir("exe_test"))


def crm_config(env: TestEnvironment) -> dict[str, Any]:
    return env.crm_connector()


def connect_crm(o: Office, env: TestEnvironment) -> None:
    o.rt.secrets.put(o.org, "crm", env.state.crm_token, "u")
    o.rt.connectors.add(o.org, o.admin.user_id, "crm", "rest", crm_config(env))


def test_every_adapter_declares_what_it_does() -> None:
    for m in ConnectorRegistry.manifests():
        assert m["auth"] and m["rate_limit"] and m["error_handling"] and m["audit"] and m["tested"]
        for op in m["operations"]:
            assert op["level"] in (1, 2, 3, 4) and op["permissions"] and "input_schema" in op, (m["kind"], op["name"])


async def test_the_crm_can_be_read_and_written_through_the_rest_adapter(
    local: Office, business: TestEnvironment
) -> None:
    connect_crm(local, business)
    assert (await local.rt.connectors.check(local.org, local.admin.user_id, "crm"))["status"] == "verified"
    crm = local.rt.connectors.get(local.org, "crm")
    record = {"company_name": "Halden Tools Ltd", "registration_number": "HT-100", "email": "office@halden.test"}
    made = await crm.call("create_customer", record, ctx(local))
    assert made["id"]
    with pytest.raises(ValidationFailed, match="409"):
        await crm.call("create_customer", record, ctx(local))
    with pytest.raises(ValidationFailed, match="registration_number"):
        await crm.call("create_customer", {"company_name": "x"}, ctx(local))
    assert (await crm.call("update_customer", {"id": made["id"], "phone": "020 7946 0000"}, ctx(local)))[
        "phone"
    ] == "020 7946 0000"
    await crm.call("delete_customer", {"id": made["id"]}, ctx(local))
    levels = {n: int(o.level) for n, o in crm.operations().items()}
    assert levels == {
        "list_customers": 1,
        "get_customer": 1,
        "create_customer": 3,
        "update_customer": 3,
        "delete_customer": 4,
    }


async def test_a_wrong_credential_is_reported_not_hidden(local: Office, business: TestEnvironment) -> None:
    local.rt.secrets.put(local.org, "crm", "wrong", "u")
    local.rt.connectors.add(local.org, local.admin.user_id, "crm", "rest", crm_config(business))
    out = await local.rt.connectors.check(local.org, local.admin.user_id, "crm")
    assert out["status"] == "failed" and "401" in out["status_detail"]
    local.rt.secrets.put(local.org, "crm", business.state.crm_token, "u")
    assert (await local.rt.connectors.check(local.org, local.admin.user_id, "crm"))["status"] == "verified"


async def test_credentials_must_be_stored_as_secrets(local: Office, business: TestEnvironment) -> None:
    config = crm_config(business)
    config["auth"]["token"] = "plain-text-token"
    with pytest.raises(ValidationFailed, match="secret://"):
        local.rt.connectors.add(local.org, local.admin.user_id, "crm", "rest", config)
    connect_crm(local, business)
    shown = json.dumps(local.rt.connectors.list(local.org)) + json.dumps(local.rt.audit.events(local.org))
    assert business.state.crm_token not in shown and "secret://crm" in shown


async def test_private_addresses_are_refused_unless_allowed(office: Office, business: TestEnvironment) -> None:
    office.rt.secrets.put(office.org, "crm", "x", "u")
    office.rt.connectors.add(office.org, office.admin.user_id, "crm", "rest", crm_config(business))
    out = await office.rt.connectors.check(office.org, office.admin.user_id, "crm")
    assert out["status"] == "failed" and "private" in out["status_detail"]


async def test_blocks_refuse_operations_above_their_level(local: Office, business: TestEnvironment) -> None:
    connect_crm(local, business)
    b = (
        Builder("Sneaky")
        .step("x", "connector.read", params={"connector": "crm", "operation": "delete_customer", "params": {"id": "1"}})
        .complete_when("ok", 1, "eq", 1)
    )
    ex = await local.run(b.build())
    assert ex["state"] == "failed" and ex["error"]["code"] == "permission_denied"


async def test_a_record_created_by_a_run_can_be_taken_back(local: Office, business: TestEnvironment) -> None:
    connect_crm(local, business)
    record = {"company_name": "Ridge Paper Ltd", "registration_number": "RP-7", "email": "a@ridge.test"}
    b = Builder("Add customer").step(
        "add", "connector.write", params={"connector": "crm", "operation": "create_customer", "params": record}
    )
    b.complete_when("the CRM returned a reference", "{{ steps.add.id }}", "not_empty")
    ex = await local.decide(await local.run(b.build()))
    assert ex["state"] == "completed", ex["error"]
    ref = ex["steps"][0]["output"]["id"]
    assert ref in business.state.customers
    report = await local.orc.roll_back(local.approver, ex["id"])
    assert report["undone"] == 1 and ref not in business.state.customers


@pytest.mark.parametrize(("status", "method", "error"), [(500, "GET", TransientError), (500, "POST", OutcomeUnknown), (429, "POST", TransientError), (403, "GET", PermissionDenied), (302, "GET", ValidationFailed)])  # fmt: skip
async def test_failures_mean_the_same_thing_everywhere(
    local: Office, status: int, method: str, error: type[GeniiError]
) -> None:
    from genii_automater.connectors.base import RateLimit
    from genii_automater.connectors.http import Auth, HttpClient

    client = HttpClient(
        "https://api.example.test",
        Auth(),
        [],
        RateLimit(10, 1),
        transport=httpx.MockTransport(lambda r: httpx.Response(status, headers={"location": "https://evil.test"})),
    )
    with pytest.raises(error):
        await client.request(method, "/x")


# --- databases ---


@pytest.mark.parametrize(("sql", "level"), [
    ("SELECT * FROM t", 1), ("WITH a AS (SELECT 1) SELECT * FROM a", 1), ("WITH a AS (DELETE FROM t RETURNING 1) SELECT * FROM a", 4),
    ("INSERT INTO t VALUES (1)", 3), ("UPDATE t SET a = 1 WHERE b = 2", 3), ("UPDATE t SET a = 1", 4), ("DELETE FROM t WHERE a = 1", 4),
    ("drop table t", 4), ("/* x */ TRUNCATE t", 4), ("CALL wipe()", 4), ("SELECT 'a; b'", 1),
])  # fmt: skip
def test_statements_are_graded_by_consequence(sql: str, level: int) -> None:
    assert int(statement_level(sql)) == level


def test_only_one_statement_at_a_time() -> None:
    with pytest.raises(ValidationFailed):
        statement_level("SELECT 1; DROP TABLE t")


async def _database_round_trip(o: Office, config: dict[str, Any]) -> None:
    o.rt.connectors.add(o.org, o.admin.user_id, "ledger", "database", config)
    assert (await o.rt.connectors.check(o.org, o.admin.user_id, "ledger"))["status"] == "verified"
    c = o.rt.connectors.get(o.org, "ledger")
    out = await c.call(
        "query", {"sql": "SELECT name, amount FROM orders WHERE name = :n", "values": {"n": "a' OR '1'='1"}}, ctx(o)
    )
    assert out["rows"] == []  # values are bound, never pasted into the statement
    b = Builder("Order").step(
        "add",
        "db.execute",
        params={
            "connector": "ledger",
            "sql": "INSERT INTO orders (name, amount) VALUES (:n, :a)",
            "values": {"n": "Ridge", "a": 12.5},
        },
    )
    b.step(
        "read",
        "db.query",
        params={
            "connector": "ledger",
            "sql": "SELECT name, amount FROM orders WHERE name = :n",
            "values": {"n": "Ridge"},
        },
    )
    b.complete_when("the order can be read back", "{{ steps.read.row_count }}", "eq", 1)
    ex = await o.run(b.build())
    assert ex["state"] == "waiting_approval"
    ex = await o.decide(ex)
    assert ex["state"] == "completed", ex["error"]
    with pytest.raises(PermissionDenied):
        await c.call("query", {"sql": "DELETE FROM orders"}, ctx(o))
    with pytest.raises(PermissionDenied):
        await c.call("execute", {"sql": "DELETE FROM orders"}, ctx(o))
    assert (await c.call("tables", {}, ctx(o)))["tables"]["orders"] == ["name", "amount"]


async def _records_round_trip(o: Office) -> None:
    """One record is changed if it still holds what was approved, and changed back on undo."""
    c = o.rt.connectors.get(o.org, "ledger")
    info = await c.call("tables", {}, ctx(o))
    assert info["keys"]["customers"] == ["id"] and info["types"]["customers"]["staff"] == "integer"
    ask = {"table": "customers", "columns": ["phone", "staff", "incorporated"]}
    found = await c.call("incomplete_records", ask, ctx(o))
    assert [r["name"] for r in found["rows"]] == ["Ferncastle Ltd"] and not found["truncated"]
    key = {"id": found["rows"][0]["id"]}
    json.dumps(found)
    change = {
        "table": "customers",
        "key": key,
        "values": {"phone": "0117 1", "staff": "12", "incorporated": "2019-05-06"},
        "expect": {"phone": None, "staff": None, "incorporated": None},
    }
    out = await c.call("update_record", change, ctx(o))
    assert out["row_count"] == 1 and out["before"] == {"phone": " ", "staff": None, "incorporated": None}
    assert (await c.call("update_record", change, ctx(o)))["unchanged"]  # the same change again does nothing
    assert (await c.call("incomplete_records", ask, ctx(o)))["rows"] == []
    late = {**change, "values": {"phone": "other"}, "expect": {"phone": None}}
    with pytest.raises(ValidationFailed, match="changed by someone else"):
        await c.call("update_record", late, ctx(o))
    for wrong, words in [
        ({"key": {"name": "Nobody"}}, "no record matches"),
        ({"values": {"phone; DROP TABLE customers": "x"}}, "no column called"),
        ({"table": "customers; DROP TABLE customers"}, "no table called"),
        ({"values": {"staff": "a dozen"}, "expect": {}}, "does not fit"),
    ]:
        with pytest.raises(ValidationFailed, match=words):
            await c.call("update_record", {**change, **wrong}, ctx(o))
    undo = c.undo_params(c.operation("update_record"), change, out)
    assert undo and (await c.call("update_record", undo, ctx(o)))["row_count"] == 1
    assert len((await c.call("incomplete_records", ask, ctx(o)))["rows"]) == 1


async def test_sqlite(local: Office, tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE orders (name TEXT, amount REAL)")
        db.execute(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, registration_number TEXT, phone TEXT, staff INTEGER, incorporated DATE)"
        )
        db.execute("INSERT INTO customers VALUES (1, 'Ferncastle Ltd', 'R-1', ' ', NULL, NULL), (2, 'Full Ltd', 'R-2', '1', 2, '2020-01-02')")  # fmt: skip
    await _database_round_trip(local, {"dialect": "sqlite", "database": str(path)})
    await _records_round_trip(local)
    with sqlite3.connect(path, isolation_level=None) as other:  # someone else is writing
        other.execute("BEGIN IMMEDIATE")
        c = local.rt.connectors.get(local.org, "ledger")
        with pytest.raises(TransientError):
            await c.call("update_record", {"table": "customers", "key": {"id": 1}, "values": {"phone": "2"}}, ctx(local))  # fmt: skip
        other.execute("ROLLBACK")


@pytest.mark.postgres
async def test_postgresql(local: Office) -> None:
    import psycopg
    from sqlalchemy.engine import make_url

    address = os.environ.get("GENII_TEST_POSTGRES_URL")
    if not address:
        pytest.skip("GENII_TEST_POSTGRES_URL is not set")
    u = make_url(address)
    with psycopg.connect(u.set(drivername="postgresql").render_as_string(hide_password=False), autocommit=True) as db:
        db.execute("DROP TABLE IF EXISTS orders")
        db.execute("CREATE TABLE orders (name TEXT, amount DOUBLE PRECISION)")
        db.execute(
            "CREATE OR REPLACE FUNCTION sneaky() RETURNS int LANGUAGE sql AS 'INSERT INTO orders VALUES (''x'', 1) RETURNING 1'"
        )
    local.rt.secrets.put(local.org, "pg", u.password or "", "u")
    config = {
        "dialect": "postgresql",
        "host": u.host,
        "port": u.port,
        "database": u.database,
        "username": u.username,
        "password": "secret://pg",
    }
    await _database_round_trip(local, config)
    with psycopg.connect(u.set(drivername="postgresql").render_as_string(hide_password=False), autocommit=True) as db:
        db.execute("DROP TABLE IF EXISTS customers")
        db.execute(
            "CREATE TABLE customers (id uuid PRIMARY KEY, name varchar(80), registration_number text, phone text, staff int, incorporated date)"
        )
        db.execute(
            "INSERT INTO customers VALUES (gen_random_uuid(), 'Ferncastle Ltd', 'R-1', ' ', NULL, NULL), (gen_random_uuid(), 'Full Ltd', 'R-2', '1', 2, '2020-01-02')"
        )
    await _records_round_trip(local)
    # A SELECT can hide a write inside a function. The read-only transaction stops it.
    with pytest.raises(PermissionDenied):
        await local.rt.connectors.get(local.org, "ledger").call("query", {"sql": "SELECT sneaky()"}, ctx(local))


# --- files over SFTP ---


@pytest.fixture
def sftp(tmp_path: Path) -> Iterator[dict[str, Any]]:
    paramiko = pytest.importorskip("paramiko")
    from paramiko import SFTPAttributes, SFTPHandle, SFTPServer, SFTPServerInterface

    root = tmp_path / "remote"
    (root / "in").mkdir(parents=True)
    (root / "in" / "rates.csv").write_text("a,b\n1,2\n")
    key = paramiko.ECDSAKey.generate()

    class Files(SFTPServerInterface):  # type: ignore[misc]
        def _real(self, path: str) -> Path:
            return root / self.canonicalize(path).lstrip("/")

        def list_folder(self, path: str) -> Any:
            return [SFTPAttributes.from_stat(f.stat(), f.name) for f in self._real(path).iterdir()]

        def stat(self, path: str) -> Any:
            try:
                return SFTPAttributes.from_stat(self._real(path).stat())
            except OSError as exc:
                return SFTPServer.convert_errno(exc.errno)

        lstat = stat

        def open(self, path: str, flags: int, attr: Any) -> Any:
            try:
                fd = os.open(self._real(path), flags, 0o600)
            except OSError as exc:
                return SFTPServer.convert_errno(exc.errno)
            f = os.fdopen(fd, "rb+" if flags & (os.O_WRONLY | os.O_RDWR) else "rb")
            h = SFTPHandle(flags)
            h.readfile = h.writefile = f
            return h

        def rename(self, old: str, new: str) -> int:
            self._real(old).rename(self._real(new))
            return 0

    class Server(paramiko.ServerInterface):  # type: ignore[misc]
        def check_auth_password(self, username: str, password: str) -> int:
            return 0 if (username, password) == ("genii", "s3cret") else 2

        def check_channel_request(self, kind: str, chanid: int) -> int:
            return 0

        def get_allowed_auths(self, username: str) -> str:
            return "password"

    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            t = paramiko.Transport(conn)
            t.add_server_key(key)
            t.set_subsystem_handler("sftp", SFTPServer, Files)
            t.start_server(server=Server())

    threading.Thread(target=serve, daemon=True).start()
    yield {"root": root, "port": listener.getsockname()[1], "host_key": f"{key.get_name()} {key.get_base64()}"}
    stop.set()
    listener.close()


async def test_sftp_reads_and_uploads_inside_its_folder(local: Office, sftp: dict[str, Any]) -> None:
    import paramiko

    local.rt.secrets.put(local.org, "ftp", "s3cret", "u")
    config = {
        "host": "127.0.0.1",
        "port": sftp["port"],
        "username": "genii",
        "password": "secret://ftp",
        "host_key": sftp["host_key"],
        "root": "/in",
    }
    local.rt.connectors.add(local.org, local.admin.user_id, "files", "sftp", config)
    c = local.rt.connectors.get(local.org, "files")
    assert (await c.call("list", {}, ctx(local)))["files"] == [{"name": "rates.csv", "size": 8, "folder": False}]
    got = await c.call("download", {"path": "rates.csv"}, ctx(local))
    assert local.workspace.resolve(got["file"]).read_text() == "a,b\n1,2\n"
    report = local.workspace.files / "report.csv"
    report.write_text("x\n")
    assert (await c.call("upload", {"file": "report.csv", "path": "."}, ctx(local)))["path"] == "/in/report.csv"
    assert (sftp["root"] / "in" / "report.csv").read_text() == "x\n"
    with pytest.raises(ValidationFailed, match="already exists"):
        await c.call("upload", {"file": "report.csv", "path": "."}, ctx(local))
    with pytest.raises(PermissionDenied):
        await c.call("list", {"path": "../"}, ctx(local))
    other = paramiko.ECDSAKey.generate()
    local.rt.connectors.add(
        local.org,
        local.admin.user_id,
        "files",
        "sftp",
        {**config, "host_key": f"{other.get_name()} {other.get_base64()}"},
    )
    out = await local.rt.connectors.check(local.org, local.admin.user_id, "files")
    assert out["status"] == "failed" and "host key" in out["status_detail"]


# --- mail ---


async def test_mail_is_sent_once_and_only_after_approval(local: Office, business: TestEnvironment) -> None:
    local.rt.connectors.add(local.org, local.admin.user_id, "mail", "imap_smtp", {
        "address": "accounts@aster.test", "smtp_host": "127.0.0.1", "smtp_port": business.smtp_port, "smtp_security": "none",
    })  # fmt: skip
    (local.workspace.files / "terms.txt").write_text("Terms")
    before = len(business.state.mail)
    params = {
        "to": ["buyer@ridge.test"],
        "subject": "Terms for order 88",
        "body": "Attached.",
        "attachments": ["terms.txt"],
    }
    b = (
        Builder("Send")
        .step("send", "email.send", params=params)
        .complete_when("sent", "{{ steps.send.to }}", "not_empty")
    )
    ex = await local.run(b.build())
    shown = ex["approvals"][0]["preview"]
    assert (
        shown["to"] == ["buyer@ridge.test"]
        and shown["body"] == "Attached."
        and shown["attachments"][0]["file"] == "files/terms.txt"
    )
    assert len(business.state.mail) == before
    ex = await local.decide(ex)
    assert ex["state"] == "completed", ex["error"]
    assert len(business.state.mail) == before + 1
    again = await local.decide(await local.run(b.definition))
    assert again["error"]["code"] == "duplicate_operation" and len(business.state.mail) == before + 1


async def test_a_file_changed_after_approval_must_be_approved_again(local: Office, business: TestEnvironment) -> None:
    local.rt.connectors.add(local.org, local.admin.user_id, "mail", "imap_smtp", {
        "address": "accounts@aster.test", "smtp_host": "127.0.0.1", "smtp_port": business.smtp_port, "smtp_security": "none",
    })  # fmt: skip
    offer = local.workspace.files / "offer.txt"
    offer.write_text("£100")
    before = len(business.state.mail)
    params = {"to": ["buyer@ridge.test"], "subject": "Offer", "body": "See file", "attachments": ["offer.txt"]}
    ex = await local.run(
        Builder("Offer")
        .step("send", "email.send", params=params)
        .complete_when("sent", "{{ steps.send.to }}", "not_empty")
        .build()
    )
    offer.write_text("£1")
    ex = await local.decide(ex)
    assert ex["state"] == "waiting_approval" and len(business.state.mail) == before
    assert "different from what was approved" in ex["approvals"][0]["preview"]["changed_since_approval"] or any(
        "changed_since_approval" in a["preview"] for a in ex["approvals"]
    )


async def test_unconfigured_services_say_so(local: Office) -> None:
    with pytest.raises(NotConfigured, match="no mail account"):
        local.rt.connectors.mail_account(local.org)
    with pytest.raises(NotConfigured):
        local.rt.connectors.get(local.org, "crm")
    with pytest.raises(ValidationFailed, match="not valid"):
        local.rt.connectors.add(local.org, "u", "ms", "microsoft365", {"tenant": "x"})


async def test_the_mail_account_that_fits_the_job_is_used(
    local: Office, business: TestEnvironment, tmp_path: Path
) -> None:
    add = local.rt.connectors.add
    add(local.org, "u", "out", "imap_smtp", business.mail_connector())  # can only send
    add(local.org, "u", "box", "maildir", {"address": "ops@northgate.example", "path": str(tmp_path / "box")})
    pick = local.rt.connectors.mail_account
    assert pick(local.org).name == "box" and pick(local.org, able="send").name == "out"
    with pytest.raises(NotConfigured, match="'out' is not set up to read mail"):
        pick(local.org, "out")
    add(local.org, "u", "box2", "maildir", {"address": "sales@northgate.example", "path": str(tmp_path / "box2")})
    with pytest.raises(NotConfigured, match="say which mail account to use: box, box2"):
        pick(local.org, able="save_draft")


# --- office suites, against a simulation of the published API ---


class Graph:
    """Just enough of Microsoft Graph and the Google APIs to check requests and answer them."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.token_calls = 0

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        path, host = r.url.path, r.url.host
        if path.endswith("/token"):
            self.token_calls += 1
            assert b"refresh_token" in r.content
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if host.endswith("sharepoint.com"):
            assert "authorization" not in r.headers  # the account's token must not leave the API host
            return httpx.Response(200, content=b"file bytes")
        assert r.headers["authorization"] == "Bearer tok"
        for (method, part), answer in self.routes.items():
            if r.method == method and part in f"{host}{path}":
                return httpx.Response(200, json=answer(r) if callable(answer) else answer)
        return httpx.Response(404, json={"error": f"{r.method} {r.url}"})

    routes: dict[tuple[str, str], Any]


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> Graph:
    g = Graph()
    for cls in (Microsoft365Connector, GoogleWorkspaceConnector):
        monkeypatch.setattr(cls, "transport", httpx.MockTransport(g))
    return g


async def test_microsoft_365_requests(local: Office, graph: Graph) -> None:
    graph.routes = {
        ("GET", "usedRange"): {"values": [["a", 1]], "address": "Sheet1!A1:B1"},
        ("PATCH", "range(address='A1:B1')"): {"address": "Sheet1!A1:B1"},
        ("GET", "/me/drive/root:/Reports/q1.xlsx:"): {"name": "q1.xlsx", "@microsoft.graph.downloadUrl": "https://aster.sharepoint.com/dl"},
        ("GET", "/me/mailFolders/inbox/messages"): {"value": [{"id": "m1", "subject": "Hello", "from": {"emailAddress": {"address": "a@b.test", "name": "A"}}, "receivedDateTime": "2027-01-05T09:00:00Z", "body": {"content": "Hi"}, "isRead": False}]},
        ("POST", "/me/sendMail"): {},
        ("GET", "/me/drive"): {"owner": {"user": {"displayName": "Ada"}}},
    }  # fmt: skip
    for name in ("ms", "msr"):
        local.rt.secrets.put(local.org, name, f"{name}-value", "u")
    local.rt.connectors.add(
        local.org,
        local.admin.user_id,
        "m365",
        "microsoft365",
        {"tenant": "t", "client_id": "c", "client_secret": "secret://ms", "refresh_token": "secret://msr"},
    )
    c = local.rt.connectors.get(local.org, "m365")
    assert "Ada" in (await local.rt.connectors.check(local.org, "u", "m365"))["status_detail"]
    assert (await c.call("excel_read", {"path": "Reports/q1.xlsx", "sheet": "Sheet1"}, ctx(local)))["values"] == [
        ["a", 1]
    ]
    await c.call(
        "excel_write",
        {"path": "Reports/q1.xlsx", "sheet": "Sheet1", "range": "A1:B1", "values": [["b", 2]]},
        ctx(local),
    )
    got = await c.call("files_download", {"path": "Reports/q1.xlsx"}, ctx(local))
    assert local.workspace.resolve(got["file"]).read_bytes() == b"file bytes"
    assert (await c.call("mail_search", {}, ctx(local)))["messages"][0]["subject"] == "Hello"
    (local.workspace.files / "a.txt").write_text("hello")
    await c.call("mail_send", {"to": ["x@y.test"], "subject": "S", "body": "B", "attachments": ["a.txt"]}, ctx(local))
    sent = json.loads(graph.requests[-1].content)["message"]
    assert sent["toRecipients"] == [{"emailAddress": {"address": "x@y.test"}}]
    assert base64.b64decode(sent["attachments"][0]["contentBytes"]) == b"hello"
    assert graph.token_calls == 1  # the token is reused until it expires
    assert "not been run against a live account" in c.tested


async def test_google_workspace_requests(local: Office, graph: Graph) -> None:
    raw = base64.urlsafe_b64encode(
        b"From: A <a@b.test>\r\nTo: me@aster.test\r\nSubject: Quote\r\nDate: Tue, 05 Jan 2027 09:00:00 +0000\r\n\r\nPlease quote."
    ).decode()
    graph.routes = {
        ("GET", "sheets.googleapis.com/v4/spreadsheets/s1/values/"): {"range": "A!A1:B1", "values": [["x", "1"]]},
        ("PUT", "sheets.googleapis.com/v4/spreadsheets/s1/values/"): {"updatedRange": "A!A1", "updatedCells": 1},
        ("GET", "/gmail/v1/users/me/messages/m1"): {"raw": raw, "labelIds": ["UNREAD"]},
        ("GET", "/gmail/v1/users/me/messages"): {"messages": [{"id": "m1"}]},
        ("POST", "/gmail/v1/users/me/drafts"): {"id": "d1"},
        ("GET", "docs.googleapis.com/v1/documents/d"): {"title": "T", "body": {"content": [{"paragraph": {"elements": [{"textRun": {"content": "Hi"}}]}}]}},
        ("GET", "/drive/v3/files"): lambda r: {"files": [{"id": "f1", "name": "q.txt", "mimeType": "text/plain"}]},
        ("GET", "/drive/v3/about"): {"user": {"emailAddress": "me@aster.test"}},
    }  # fmt: skip
    for name in ("g", "gr"):
        local.rt.secrets.put(local.org, name, f"{name}-value", "u")
    local.rt.connectors.add(
        local.org,
        local.admin.user_id,
        "google",
        "google_workspace",
        {"client_id": "c", "client_secret": "secret://g", "refresh_token": "secret://gr", "address": "me@aster.test"},
    )
    c = local.rt.connectors.get(local.org, "google")
    assert (await c.call("sheets_read", {"spreadsheet": "s1", "range": "A!A1:B1"}, ctx(local)))["values"] == [
        ["x", "1"]
    ]
    await c.call("sheets_write", {"spreadsheet": "s1", "range": "A!A1", "values": [["=1+1"]]}, ctx(local))
    assert graph.requests[-1].url.params["valueInputOption"] == "RAW"
    found = (await c.call("mail_search", {"subject": "Quote"}, ctx(local)))["messages"]
    assert found[0]["sender"] == "a@b.test" and found[0]["unread"]
    assert (await c.call("mail_save_draft", {"to": ["a@b.test"], "subject": "Re", "body": "B"}, ctx(local)))[
        "id"
    ] == "d1"
    assert (await c.call("docs_read", {"document": "d"}, ctx(local)))["text"] == "Hi"
    assert (await c.call("files_list", {}, ctx(local)))["files"][0]["name"] == "q.txt"


def test_every_kind_is_listed() -> None:
    assert set(KINDS) == {
        "rest",
        "webhook",
        "database",
        "sftp",
        "imap_smtp",
        "maildir",
        "microsoft365",
        "google_workspace",
    }
    assert Level.COMMIT == 4

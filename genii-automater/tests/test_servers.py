"""Connectors against the real server programs, started for the test when they are installed."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from genii_automater.core.errors import NotConfigured, NotFound, PermissionDenied
from genii_automater.office.email import Draft, ImapSmtpProvider, SearchQuery

from .conftest import Office
from .test_connectors import _database_round_trip, ctx, local  # noqa: F401 - a fixture


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for(port: int, process: subprocess.Popen[bytes]) -> None:
    for _ in range(200):
        assert process.poll() is None, "the server stopped while starting"
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise AssertionError("the server did not start")


# --- IMAP, with Dovecot --------------------------------------------------------------------------


@pytest.fixture
def imap(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    if not shutil.which("dovecot") or os.geteuid() != 0:
        pytest.skip("needs Dovecot, started as root")
    port = free_port()
    tmp_path = Path(tempfile.mkdtemp(prefix="genii-imap-"))  # the server's own users must be able to enter it
    tmp_path.chmod(0o755)
    cert, key, conf, mail = (tmp_path / n for n in ("cert.pem", "key.pem", "dovecot.conf", "mail"))
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cert], check=True, capture_output=True)  # fmt: skip
    mail.mkdir()
    shutil.chown(mail, "nobody")
    (tmp_path / "users").write_text("ada@aster.test:{PLAIN}a mail password\n")
    conf.write_text(f"""
base_dir = {tmp_path}/run
state_dir = {tmp_path}/state
log_path = {tmp_path}/log
protocols = imap
listen = 127.0.0.1
first_valid_uid = 1
ssl = required
ssl_cert = <{cert}
ssl_key = <{key}
mail_location = maildir:{mail}/%u
passdb {{
  driver = passwd-file
  args = {tmp_path}/users
}}
userdb {{
  driver = static
  args = uid=nobody gid=nogroup home={mail}/%u
}}
service imap-login {{
  inet_listener imap {{
    port = 0
  }}
  inet_listener imaps {{
    port = {port}
    ssl = yes
  }}
}}
namespace inbox {{
  inbox = yes
  mailbox Drafts {{
    auto = create
  }}
  mailbox Entwürfe {{
    auto = create
  }}
  mailbox Handled {{
    auto = create
  }}
}}
""")
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    server = subprocess.Popen(["dovecot", "-F", "-c", str(conf)])
    try:
        wait_for(port, server)
        yield {"address": "ada@aster.test", "password": "a mail password", "imap_host": "localhost", "imap_port": port}
    finally:
        server.terminate()
        server.wait(20)
        shutil.rmtree(tmp_path)


def test_a_real_mailbox(imap: dict[str, Any]) -> None:
    box = ImapSmtpProvider(**imap)
    # Messages are put in place the way a server receives them: appended to the inbox.
    inbox = ImapSmtpProvider(**imap, drafts_folder="INBOX")
    for subject, body in (("Order 88", "Where is my order?"), ("Grüße aus Köln", "Hallo"), ("Invoice", "Attached")):
        inbox.save_draft(Draft(to=["ada@aster.test"], subject=subject, body=body))
    found = box.search(SearchQuery())
    assert [m.subject for m in found] == ["Invoice", "Grüße aus Köln", "Order 88"] and all(m.unread for m in found)
    assert [m.subject for m in box.search(SearchQuery(subject="order"))] == ["Order 88"]
    assert [m.subject for m in box.search(SearchQuery(subject="Grüße"))] == ["Grüße aus Köln"]
    assert box.search(SearchQuery(since=date(2020, 1, 1), limit=1))[0].body.strip() == "Attached"
    assert len(box.search(SearchQuery(unread_only=True))) == 3  # looking does not mark anything as read

    box.save_draft(Draft(to=["buyer@ridge.test"], subject="Re: Order 88", body="It ships today."))
    (draft,) = box.search(SearchQuery(folder="Drafts"))
    assert draft.subject == "Re: Order 88"
    ImapSmtpProvider(**imap, drafts_folder="Entwürfe").save_draft(Draft(to=["x@y.test"], subject="Umlaut", body="."))
    assert [m.subject for m in box.search(SearchQuery(folder="Entwürfe"))] == ["Umlaut"]

    # Moving one message leaves alone what somebody else has marked as deleted.
    conn = box._open()
    conn.select("INBOX")
    conn.uid("STORE", found[0].id, "+FLAGS", r"(\Deleted)")
    conn.logout()
    box.move(found[2].id, "Handled")
    assert [m.subject for m in box.search(SearchQuery(folder="Handled"))] == ["Order 88"]
    assert [m.subject for m in box.search(SearchQuery())] == ["Invoice", "Grüße aus Köln"]

    with pytest.raises(NotFound):
        box.search(SearchQuery(folder="Nowhere"))
    with pytest.raises(NotFound):
        box.move(found[1].id, "Nowhere")
    with pytest.raises(NotConfigured, match="refused the sign-in"):
        ImapSmtpProvider(**{**imap, "password": "wrong"}).search(SearchQuery())


# --- MySQL, with MariaDB -------------------------------------------------------------------------


@pytest.fixture
def mysql(tmp_path: Path) -> Iterator[int]:
    pytest.importorskip("pymysql")
    if not shutil.which("mariadbd") or not shutil.which("mariadb-install-db"):
        pytest.skip("needs MariaDB")
    data, port = tmp_path / "mysql", free_port()
    user = "root" if os.geteuid() == 0 else os.environ["USER"]
    subprocess.run(["mariadb-install-db", "--no-defaults", f"--datadir={data}", "--auth-root-authentication-method=normal",
                    "--skip-test-db", f"--user={user}"], check=True, capture_output=True)  # fmt: skip
    server = subprocess.Popen(["mariadbd", "--no-defaults", f"--datadir={data}", f"--port={port}", f"--user={user}", "--bind-address=127.0.0.1",
                               f"--socket={tmp_path}/s", "--innodb-flush-log-at-trx-commit=0"], stderr=subprocess.DEVNULL)  # fmt: skip
    try:
        wait_for(port, server)
        yield port
    finally:
        server.terminate()
        server.wait(30)


async def test_mysql(local: Office, mysql: int) -> None:  # noqa: F811
    import pymysql

    with pymysql.connect(host="127.0.0.1", port=mysql, user="root", autocommit=True) as db, db.cursor() as run:
        for sql in (
            "CREATE DATABASE ledger",
            "CREATE TABLE ledger.orders (name VARCHAR(80), amount DOUBLE)",
            "CREATE FUNCTION ledger.sneaky() RETURNS INT MODIFIES SQL DATA BEGIN INSERT INTO orders VALUES ('x', 1); RETURN 1; END",
            "CREATE USER genii@'127.0.0.1' IDENTIFIED BY 'a database password'",
            "GRANT ALL ON ledger.* TO genii@'127.0.0.1'",
        ):
            run.execute(sql)
    local.rt.secrets.put(local.org, "db", "a database password", "u")
    config = {"dialect": "mysql", "host": "127.0.0.1", "port": mysql, "database": "ledger", "username": "genii"}
    await _database_round_trip(local, {**config, "password": "secret://db"})
    with pytest.raises(PermissionDenied):
        await local.rt.connectors.get(local.org, "ledger").call("query", {"sql": "SELECT sneaky()"}, ctx(local))

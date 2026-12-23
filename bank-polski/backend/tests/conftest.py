"""Tests run against real PostgreSQL. A template database is seeded once; every worker process works on its own copy."""
import fcntl
import os
import tempfile
import time
import uuid
from datetime import date

import psycopg
import pytest

WORKER = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
HOST = os.environ.get("BP_TEST_HOST", "localhost:5432")
OWNER = f"postgresql://bp_owner:dev-owner@{HOST}"
TEMPLATE, DATABASE = "bankpolski_template", f"bankpolski_{WORKER}"
os.environ.update(BP_ENV="test", BP_LOG_LEVEL="CRITICAL", PGOPTIONS="-c synchronous_commit=off", BP_DATABASE_URL=f"postgresql://bp_app:dev-app@{HOST}/{DATABASE}", BP_OWNER_DATABASE_URL=f"{OWNER}/{DATABASE}")
END = date(2026, 6, 12)


def _admin(*statements: str):
    with psycopg.connect(f"{OWNER}/postgres", autocommit=True) as c:
        for s in statements:
            c.execute(s)


def _build_template():
    """Seed the template in a separate process so that this one never holds a connection to it."""
    import subprocess
    import sys
    env = {**os.environ, "BP_DATABASE_URL": f"postgresql://bp_app:dev-app@{HOST}/{TEMPLATE}", "BP_OWNER_DATABASE_URL": f"{OWNER}/{TEMPLATE}"}
    _admin(f"DROP DATABASE IF EXISTS {TEMPLATE} WITH (FORCE)", f"CREATE DATABASE {TEMPLATE}")
    for command in (["migrate"], ["seed", "--profile", "test", "--end", str(END)]):
        subprocess.run([sys.executable, "-m", "bankpolski.cli", *command], env=env, check=True, capture_output=True)


@pytest.fixture(scope="session", autouse=True)
def database():
    run = os.environ.get("PYTEST_XDIST_TESTRUNUID", uuid.uuid4().hex)
    with open(os.path.join(tempfile.gettempdir(), "bankpolski-template.lock"), "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.seek(0)
        if lock.read() != run:
            _build_template()
            lock.truncate(0)
            lock.write(run)
            lock.flush()
        _admin(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)", f"CREATE DATABASE {DATABASE} TEMPLATE {TEMPLATE}")
    yield
    from bankpolski.shared.db import close_pool
    close_pool()
    _admin(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")


@pytest.fixture
def user():
    """user("cro") -> Principal"""
    from bankpolski.shared.auth import load_principal
    from bankpolski.shared.db import transaction

    def load(username):
        with transaction() as db:
            return load_principal(db, db.need("SELECT id FROM iam.users WHERE username=%s", (username,))["id"])
    return load


@pytest.fixture
def tx(user):
    """with tx("dealer") as db: ..."""
    from bankpolski.shared.db import transaction
    return lambda username="system", **kw: transaction(user(username), "test", **kw)


@pytest.fixture
def approve(tx):
    """approve("payment", 7, "payments.supervisor") - every named person votes in their own transaction."""
    from bankpolski.shared import approvals

    def run(entity_type, entity_id, *voters, decision="APPROVE"):
        for v in voters:
            with tx(v) as db:
                r = db.need("SELECT id FROM iam.approval_requests WHERE entity_type=%s AND entity_id=%s AND status='PENDING' ORDER BY id DESC", (entity_type, str(entity_id)))
                out = approvals.vote(db, r["id"], decision, "test")
        return out
    return run


@pytest.fixture(scope="session")
def bank(database):
    """Ids of seeded people and accounts used by many tests."""
    from bankpolski.shared.db import transaction
    with transaction() as db:
        def cust(name):
            return db.need("SELECT id FROM crm.customers WHERE display_name=%s", (name,))["id"]

        def account(customer, product, ccy="PLN"):
            return db.need("SELECT a.id, a.number FROM core.accounts a WHERE customer_id=%s AND product_code LIKE %s AND currency=%s ORDER BY id LIMIT 1", (customer, product, ccy))
        klara, flota = cust("Klara Jaskółka"), cust("Bursztynowa Flota S.A.")
        return {"klara": klara, "flota": flota, "klara_account": account(klara, "KONTO%"), "klara_savings": account(klara, "OSZCZ%"), "klara_eur": account(klara, "%WALUT%", "EUR"),
                "flota_account": account(flota, "BIZNES"), "flota_eur": account(flota, "%WALUT%", "EUR"),
                "other": db.need("SELECT a.id, a.number, a.customer_id FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id WHERE c.kind='INDIVIDUAL' AND a.customer_id<>%s AND a.product_code LIKE 'KONTO%%' AND a.currency='PLN' ORDER BY a.id LIMIT 1", (klara,)),
                "unverified": db.need("SELECT id FROM crm.customers WHERE kyc_status='UNVERIFIED' ORDER BY id LIMIT 1")["id"]}


@pytest.fixture
def external_iban():
    """A valid account number at a sandbox bank. The last four digits trigger simulated outcomes."""
    from bankpolski.shared.validators import make_iban, sort_code
    return lambda tail="1234", bank="9991": make_iban(sort_code(bank + "001"), f"{uuid.uuid4().int % 10**12:012d}{tail}")


@pytest.fixture
def key():
    return lambda: f"test:{uuid.uuid4()}"


@pytest.fixture(scope="session")
def http(database):
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient

        from bankpolski.app import app
        return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def api(http, user):
    """api("advisor").post(path, json=...) with a real session; step_up=True adds a fresh second factor."""
    from bankpolski.shared.crypto import new_token
    from bankpolski.shared.db import transaction

    class Client:
        def __init__(self, username, step_up):
            token, hashed = new_token()
            with transaction() as db:
                db.exec("""INSERT INTO iam.sessions(user_id, token_hash, mfa_verified, expires_at, step_up_until) VALUES (%s,%s,true, now()+interval '1 hour', CASE WHEN %s THEN now()+interval '5 minutes' END)""", (user(username).user_id, hashed, step_up))
            self.headers = {"Authorization": f"Bearer {token}"}

        def __getattr__(self, method):
            def call(path, *, key=None, **kw):
                headers = {**self.headers, **({"Idempotency-Key": key or str(uuid.uuid4())} if method != "get" else {}), **kw.pop("headers", {})}
                return getattr(http, method)("/api/v1" + path, headers=headers, **kw)
            return call
    return lambda username, step_up=False: Client(username, step_up)


def expect(code):
    """with expect("INSUFFICIENT_FUNDS"): ... for errors raised by services or by the database."""
    import contextlib

    from bankpolski.shared.errors import DomainError, from_database

    @contextlib.contextmanager
    def check():
        try:
            yield
        except DomainError as err:
            assert err.code == code, f"expected {code}, got {err.code} {err.details}"
        except psycopg.Error as err:
            found = from_database(err)
            assert found and found.code == code, f"expected {code}, got {err}"
        else:
            pytest.fail(f"expected {code}, nothing was raised")
    return check()


@pytest.fixture
def next_day(user):
    """Close business days until `days` have passed; returns the new business date."""
    from bankpolski.services.core import eod
    from bankpolski.shared.db import transaction

    def run(days=1):
        for _ in range(days):
            eod.run(user("system"))
        with transaction() as db:
            return db.today
    return run


def wait_for(fn, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if v := fn():
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")

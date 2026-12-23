"""The Rust verifier against a healthy and a manipulated copy of the database. Skipped where the binary has not been built."""
import json
import os
import pathlib
import subprocess

import psycopg
import pytest
from conftest import OWNER, TEMPLATE, WORKER, _admin

BINARY = pathlib.Path(os.environ.get("BP_LEDGER_ENGINE", pathlib.Path(__file__).parents[2] / "ledger-engine/target/release/ledger-engine"))
pytestmark = pytest.mark.skipif(not BINARY.exists(), reason="ledger-engine is not built")
COPY = f"bankpolski_tamper_{WORKER}"


@pytest.fixture
def copy(database):
    _admin(f"DROP DATABASE IF EXISTS {COPY} WITH (FORCE)", f"CREATE DATABASE {COPY} TEMPLATE {TEMPLATE}")
    yield f"{OWNER}/{COPY}"
    _admin(f"DROP DATABASE IF EXISTS {COPY} WITH (FORCE)")


def verify(url):
    r = subprocess.run([str(BINARY), "verify", "--threads", "2"], env={**os.environ, "BP_DATABASE_URL": url}, capture_output=True, text=True)
    return r.returncode, json.loads(r.stdout)


def tamper(url, *statements):
    with psycopg.connect(url) as c:
        for t in ("journals", "entries", "balances", "ledger_seals"):
            c.execute(f"ALTER TABLE core.{t} DISABLE TRIGGER USER")
        for s in statements:
            c.execute(s)


def test_healthy_ledger(copy):
    code, r = verify(copy)
    assert code == 0 and r["ok"] and r["journals"] > 100 and r["seals"] >= 2


@pytest.mark.parametrize("statements, found", [
    (["UPDATE core.entries SET amount=amount+100 WHERE journal_id=(SELECT from_journal FROM core.ledger_seals ORDER BY id LIMIT 1)"], {"JOURNAL_CHANGED", "SEAL_BROKEN", "BALANCE_DIFFERS"}),
    (["UPDATE core.balances SET credit_total=credit_total+1 WHERE account_id=(SELECT min(account_id) FROM core.balances)"], {"BALANCE_DIFFERS"}),
    (["DELETE FROM core.ledger_seals WHERE id=(SELECT min(id) FROM core.ledger_seals)"], {"CHAIN_BROKEN"}),
    (["UPDATE core.journals SET booking_date=booking_date-30 WHERE id=(SELECT max(id) FROM core.journals)"], {"JOURNAL_CHANGED"})])
def test_manipulation_is_found(copy, statements, found):
    tamper(copy, *statements)
    code, r = verify(copy)
    assert code == 1 and found <= {p["check"] for p in r["examples"]}

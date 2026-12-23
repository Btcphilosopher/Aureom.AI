"""The posting engine: balance, immutability, idempotency, isolation."""
import random
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

import psycopg
import pytest
from conftest import expect

from bankpolski.services.core.router import check_integrity
from bankpolski.shared import ledger
from bankpolski.shared.config import settings
from bankpolski.shared.ledger import balance, cr, dr, gl, post


def owner():
    return psycopg.connect(settings().owner_database_url)


def move(db, a, b, amount, key, **kw):
    return post(db, "TEST", "test", [dr(a, amount, "PLN"), cr(b, amount, "PLN")], key, **kw)


def test_transfer_changes_both_balances(tx, bank, key):
    a, b = bank["klara_account"]["id"], bank["other"]["id"]
    with tx() as db:
        before = balance(db, a)["balance"], balance(db, b)["balance"]
        j = move(db, a, b, D("100.10"), key())
        assert (balance(db, a)["balance"], balance(db, b)["balance"]) == (before[0] - D("100.10"), before[1] + D("100.10"))
        lines = db.all("SELECT side, balance_after FROM core.entries WHERE journal_id=%s ORDER BY line_no", (j["id"],))
        assert [x["balance_after"] for x in lines] == [before[0] - D("100.10"), before[1] + D("100.10")]


@pytest.mark.parametrize("entries, code", [
    (lambda a, b: [dr(a, D(10), "PLN"), cr(b, D("9.99"), "PLN")], "UNBALANCED_JOURNAL"),
    (lambda a, b: [dr(a, D(10), "PLN")], "UNBALANCED_JOURNAL"),
    (lambda a, b: [dr(a, D("0.001"), "PLN"), cr(b, D("0.001"), "PLN")], "INVALID_AMOUNT"),
    (lambda a, b: [dr(a, D(-5), "PLN"), cr(b, D(-5), "PLN")], "INVALID_AMOUNT"),
    (lambda a, b: [dr(a, D(5), "EUR"), cr(b, D(5), "EUR")], "CURRENCY_MISMATCH"),
    (lambda a, b: [dr(999999999, D(5), "PLN"), cr(b, D(5), "PLN")], "ACCOUNT_NOT_FOUND"),
    (lambda a, b: [dr(a, D(10) ** 9, "PLN"), cr(b, D(10) ** 9, "PLN")], "INSUFFICIENT_FUNDS")])
def test_invalid_journals_are_refused(tx, bank, key, entries, code):
    with expect(code), tx() as db:
        post(db, "TEST", "test", entries(bank["klara_account"]["id"], bank["other"]["id"]), key())


def test_each_currency_must_balance_on_its_own(tx, key):
    """100 PLN against 100 EUR balances numerically but not per currency."""
    with expect("UNBALANCED_JOURNAL"), tx() as db:
        post(db, "TEST", "test", [dr(gl(db, "1020", "PLN"), D(100), "PLN"), cr(gl(db, "1110", "EUR"), D(100), "EUR")], key())


def test_idempotency(tx, bank, key):
    a, b, k = bank["klara_account"]["id"], bank["other"]["id"], key()
    with tx() as db:
        first, start = move(db, a, b, D(7), k), balance(db, a)["balance"]
    with tx() as db:
        assert move(db, a, b, D(7), k)["id"] == first["id"]
        assert balance(db, a)["balance"] == start
    with expect("IDEMPOTENCY_CONFLICT"), tx() as db:
        move(db, a, b, D(8), k)


def test_same_key_at_the_same_time_posts_once(tx, bank, key):
    a, b, k = bank["klara_account"]["id"], bank["other"]["id"], key()

    def once(_):
        with tx() as db:
            return move(db, a, b, D(3), k)["id"]
    with ThreadPoolExecutor(8) as pool:
        assert len(set(pool.map(once, range(8)))) == 1


def test_reversal_is_a_new_journal(tx, bank, key):
    a, b = bank["klara_account"]["id"], bank["other"]["id"]
    with tx() as db:
        start = balance(db, a)["balance"]
        j = move(db, a, b, D(55), key())
        r = ledger.reverse(db, j["id"], "wrong recipient")
        assert r["reversal_of"] == j["id"] and balance(db, a)["balance"] == start
        assert db.one("SELECT * FROM core.journals WHERE id=%s", (j["id"],))["content_hash"] == j["content_hash"]
    with expect("ALREADY_REVERSED"), tx() as db:
        ledger.reverse(db, j["id"], "again")
    with expect("CANNOT_REVERSE_REVERSAL"), tx() as db:
        ledger.reverse(db, r["id"], "reverse the reversal")


@pytest.mark.parametrize("sql", ["INSERT INTO core.journals(txn_id) VALUES ('x')", "UPDATE core.entries SET amount=1", "DELETE FROM core.entries", "UPDATE core.balances SET credit_total=0", "DELETE FROM core.journals", "DELETE FROM audit.records", "UPDATE audit.records SET action='x'", "UPDATE core.ledger_seals SET seal_hash='x'"])
def test_application_role_cannot_touch_the_books(tx, sql):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx() as db:
        db.exec(sql)


@pytest.mark.parametrize("sql", ["UPDATE core.entries SET amount=amount+1", "DELETE FROM core.journals", "UPDATE audit.records SET action='x'"])
def test_even_the_owner_cannot_change_posted_records(sql):
    with pytest.raises(psycopg.Error) as err, owner() as c:
        c.execute(sql)
    assert "IMMUTABLE_RECORD" in str(err.value)


def test_owner_cannot_insert_an_unbalanced_journal(bank):
    """The deferred constraint protects the ledger even from code that bypasses the posting function."""
    with pytest.raises(psycopg.Error), owner() as c:
        j = c.execute("""INSERT INTO core.journals(txn_id, idempotency_key, kind, description, booking_date, value_date, source_service, request_hash, content_hash)
            VALUES ('T-X','direct','TEST','x',core.business_date(),core.business_date(),'test','x','x') RETURNING id""").fetchone()[0]
        c.execute("INSERT INTO core.entries(journal_id, line_no, account_id, side, amount, currency, fx_rate, amount_pln, booking_date, balance_after) VALUES (%s,1,%s,'D',5,'PLN',1,5,core.business_date(),0)", (j, bank["klara_account"]["id"]))


def test_blocked_and_closed_accounts(tx, bank, key):
    a, b = bank["other"]["id"], bank["klara_account"]["id"]
    with pytest.raises(ZeroDivisionError), tx() as db:  # rolled back at the end
        db.exec("UPDATE core.accounts SET block_debit=true WHERE id=%s", (a,))
        with expect("ACCOUNT_BLOCKED"), db.conn.transaction():
            move(db, a, b, D(1), key())
        move(db, b, a, D(1), key())  # credits still arrive
        raise ZeroDivisionError


def test_holds_reduce_available_funds(tx, bank, key):
    from bankpolski.services.accounts.service import place_hold, release_hold
    a, b = bank["klara_savings"]["id"], bank["klara_account"]["id"]
    with tx() as db:
        have = balance(db, a)
        h = place_hold(db, a, have["available"] - 10, "court order", None)
        assert balance(db, a)["balance"] == have["balance"] and balance(db, a)["available"] == 10
        with expect("INSUFFICIENT_FUNDS"), db.conn.transaction():
            move(db, a, b, D(11), key())
        release_hold(db, h["id"])
        assert balance(db, a)["available"] == have["available"]


def test_concurrent_transfers_never_overdraw(tx, bank):
    """Eight threads fight over 100 PLN. Exactly ten withdrawals of 10 may succeed."""
    with tx() as db:
        c = db.one("SELECT * FROM crm.customers WHERE id=%s", (bank["klara"],))
        from bankpolski.services.accounts.service import open_account
        a = open_account(db, c["id"], "OSZCZEDNOSCIOWE", funding_account_id=bank["klara_account"]["id"], amount=D(100))["id"]

    def withdraw(i):
        try:
            with tx() as db:
                move(db, a, bank["klara_account"]["id"], D(10), f"race:{a}:{i}")
                return True
        except psycopg.Error:
            return False
    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(withdraw, range(40))) == 10
    with tx() as db:
        assert balance(db, a)["balance"] == 0


def test_random_concurrent_transfers_keep_the_books_balanced(tx, bank, key):
    """Opposite directions at the same time would deadlock if accounts were not locked in a fixed order."""
    with tx() as db:
        ids = [r["id"] for r in db.all("SELECT id FROM core.accounts WHERE kind='CUSTOMER' AND currency='PLN' AND matures_on IS NULL AND status='ACTIVE' ORDER BY id LIMIT 6")]
        total = db.val("SELECT sum(balance) FROM core.account_balances WHERE account_id = ANY(%s)", (ids,))

    def work(seed):
        rng = random.Random(seed)
        for _ in range(15):
            a, b = rng.sample(ids, 2)
            with tx() as db:
                if balance(db, a)["available"] > 5000:
                    move(db, a, b, D(rng.randint(1, 9999)) / 100, key())
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(work, range(8)))
    with tx() as db:
        assert db.val("SELECT sum(balance) FROM core.account_balances WHERE account_id = ANY(%s)", (ids,)) == total
        assert check_integrity(db)["ok"]


def test_currency_exchange_goes_through_the_position_account(tx, bank, key):
    with tx() as db:
        j = post(db, "TEST", "fx", ledger.fx_entries(db, bank["klara_account"]["id"], "PLN", D("430.00"), bank["klara_eur"]["id"], "EUR", D("100.00")), key())
        lines = db.all("SELECT e.currency, sum(CASE side WHEN 'D' THEN amount ELSE -amount END) AS net, count(*) AS n FROM core.entries e WHERE journal_id=%s GROUP BY 1", (j["id"],))
        assert all(x["net"] == 0 and x["n"] == 2 for x in lines) and len(lines) == 2


def test_seal_detects_manipulation(tx):
    """Someone with full control of the database changes an old journal: the seal no longer matches."""
    with tx() as db:
        assert check_integrity(db)["ok"]
    with owner() as c:
        c.execute("ALTER TABLE core.journals DISABLE TRIGGER USER")
        c.execute("UPDATE core.journals SET content_hash=repeat('0',64) WHERE id=(SELECT from_journal FROM core.ledger_seals ORDER BY id LIMIT 1)")
        found = c.execute("""SELECT count(*) FROM core.ledger_seals s WHERE s.seal_hash <> (SELECT encode(sha256(convert_to(s.prev_hash || string_agg(j.content_hash,'' ORDER BY j.id),'UTF8')),'hex') FROM core.journals j WHERE j.id BETWEEN s.from_journal AND s.to_journal)""").fetchone()[0]
        c.rollback()
    assert found == 1

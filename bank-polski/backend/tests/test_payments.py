import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from decimal import Decimal as D

import pytest
from conftest import expect

from bankpolski.services.payments import rails
from bankpolski.services.payments import service as payments
from bankpolski.shared.ledger import balance


@pytest.fixture
def pay(tx, bank, external_iban, key):
    def run(amount, username="payments.operator", account=None, iban=None, **kw):
        with tx(username) as db:
            return payments.create(db, debtor_account_id=account or bank["klara_account"]["id"], creditor_name=kw.pop("name", "Odbiorca Testowy"), creditor_iban=iban or external_iban(), amount=D(amount), title="test", key=kw.pop("key", None) or key(), **kw)
    return run


def test_internal_payment_settles_at_once(tx, bank, pay):
    with tx() as db:
        before = balance(db, bank["other"]["id"])["balance"]
    p = pay("25.50", iban=bank["other"]["number"])
    assert (p["rail"], p["status"], p["direction"]) == ("INTERNAL", "SETTLED", "INTERNAL")
    with tx() as db:
        assert balance(db, bank["other"]["id"])["balance"] == before + D("25.50")


def test_elixir_waits_for_the_session(tx, pay):
    p = pay("60")
    assert (p["rail"], p["status"]) == ("ELIXIR", "ACCEPTED")
    with tx("payments.operator") as db:
        payments.run_session(db, "ELIXIR")
        done = db.one("SELECT * FROM payments.payments WHERE id=%s", (p["id"],))
        events = [e["to_status"] for e in db.all("SELECT to_status FROM payments.events WHERE payment_id=%s ORDER BY id", (p["id"],))]
    assert done["status"] == "SETTLED" and done["completed_at"] and events == ["SCHEDULED", "ACCEPTED", "SENT", "SETTLED"]


def test_express_elixir_and_routing(pay):
    p = pay("60", instant=True)
    assert (p["rail"], p["status"]) == ("EXPRESS_ELIXIR", "SETTLED")
    assert payments.choose_rail("DE89370400440532013000", "EUR", False, D(100)) == "SEPA"
    assert payments.choose_rail("PL61109010140000071219812874", "PLN", False, D(2_000_000)) == "SORBNET"
    assert payments.choose_rail("12345678", "USD", False, D(100)) == "SWIFT"


def test_failed_payment_returns_the_money(tx, bank, pay, external_iban):
    """A sandbox account ending in 0404 does not exist at the other bank (AC04)."""
    a = bank["klara_account"]["id"]
    with tx() as db:
        before = balance(db, a)["balance"]
    p = pay("33.30", iban=external_iban("0404"))
    with tx("payments.operator") as db:
        payments.run_session(db, "ELIXIR")
        assert db.one("SELECT status, failure_code FROM payments.payments WHERE id=%s", (p["id"],)) == {"status": "FAILED", "failure_code": "AC04"}
        assert balance(db, a)["balance"] == before


def test_refusals(pay, bank, external_iban, tx):
    with expect("INSUFFICIENT_FUNDS"):
        pay("900000")
    with expect("SAME_ACCOUNT"):
        pay("1", iban=bank["klara_account"]["number"])
    with expect("INVALID_IBAN"):
        pay("1", iban=external_iban()[:-1] + "X")
    with expect("CURRENCY_MISMATCH"):
        pay("1", iban=bank["klara_eur"]["number"])
    with expect("COUNTRY_PROHIBITED"):
        with tx() as db:
            country = db.val("SELECT country FROM compliance.country_risk WHERE level='PROHIBITED' ORDER BY 1 LIMIT 1")
        pay("1", iban="123456789", currency="USD", creditor_country=country, creditor_bic="TSTDUS33XXX")
    with expect("INVALID_AMOUNT"):
        pay("1.005")


def test_same_key_pays_once(pay, external_iban):
    iban = external_iban()
    a, b = pay("12", iban=iban, key="retry-1234567"), pay("12", iban=iban, key="retry-1234567")
    assert a["id"] == b["id"]
    with expect("IDEMPOTENCY_CONFLICT"):
        pay("13", iban=iban, key="retry-1234567")


def test_someone_elses_account(pay, bank):
    with expect("ACCOUNT_NOT_FOUND"):
        pay("1", account=bank["other"]["id"], customer_id=bank["klara"])


def test_sanctions_hit_is_held_until_compliance_decides(tx, pay, approve, bank):
    from bankpolski.services.compliance.service import resolve_screening
    a = bank["klara_account"]["id"]
    with tx() as db:
        before = balance(db, a)["balance"]
    p = pay("150", name="DEMONSTRACJA EXPORT-IMPORT")
    assert p["status"] == "HELD"
    with tx("head.compliance") as db:
        assert balance(db, a)["balance"] == before
        s = db.need("SELECT id FROM compliance.screenings WHERE payment_id=%s AND status='POTENTIAL_MATCH'", (p["id"],))
        resolve_screening(db, s["id"], True, "Confirmed match with the sanctions list")
        assert db.val("SELECT status FROM payments.payments WHERE id=%s", (p["id"],)) == "REJECTED"
    p = pay("150", name="Demonstracja Export Import")
    with tx("head.compliance") as db:
        s = db.need("SELECT id FROM compliance.screenings WHERE payment_id=%s AND status='POTENTIAL_MATCH'", (p["id"],))
        resolve_screening(db, s["id"], False, "Different entity, registration number does not match")
        assert db.val("SELECT status FROM payments.payments WHERE id=%s", (p["id"],)) == "ACCEPTED"


def test_large_payment_needs_the_bank_and_four_eyes(tx, bank, approve, external_iban, key):
    with tx("payments.operator") as db:
        rich = db.need("""SELECT a.id FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id WHERE a.product_code='BIZNES' AND a.customer_id<>%s ORDER BY b.balance DESC LIMIT 1""", (bank["flota"],))["id"]
        have = balance(db, rich)["available"]
        db.user = db.user
    if have < 1_100_000:
        with tx() as db:
            payments.receive(db, creditor_iban=db.val("SELECT number FROM core.accounts WHERE id=%s", (rich,)), debtor_name="Inwestor", debtor_iban=None, amount=D(2_000_000), currency="PLN", title="x", rail="ELIXIR", key=key())
    with tx("payments.supervisor") as db:
        p = payments.create(db, debtor_account_id=rich, creditor_name="Dostawca", creditor_iban=external_iban(), amount=D(1_000_000), title="x", key=key())
        assert p["status"] == "PENDING_APPROVAL"
    with expect("FOUR_EYES_VIOLATION"):
        approve("payment", p["id"], "payments.supervisor")
    with expect("FORBIDDEN"):
        approve("payment", p["id"], "advisor")
    approve("payment", p["id"], "head.corporate")
    with tx() as db:
        assert db.val("SELECT status FROM payments.payments WHERE id=%s", (p["id"],)) == "ACCEPTED"


def test_company_signatories(tx, bank, approve, pay):
    """The seeded company requires one signature from 50,000 PLN."""
    a = bank["flota_account"]["id"]
    assert pay("49999", "firma", a, customer_id=bank["flota"])["status"] == "ACCEPTED"
    p = pay("50000", "firma", a, customer_id=bank["flota"])
    assert p["status"] == "PENDING_APPROVAL"
    with expect("FORBIDDEN"):
        approve("payment", p["id"], "payments.supervisor")  # bank staff cannot sign for the company
    approve("payment", p["id"], "firma.prezes")
    with tx() as db:
        assert db.val("SELECT status FROM payments.payments WHERE id=%s", (p["id"],)) == "ACCEPTED"


def test_scheduled_payment_runs_on_its_day(tx, pay, next_day):
    with tx() as db:
        day = db.today + timedelta(1)
    p, cancelled = pay("44", execute_on=day), pay("45", execute_on=day)
    assert p["status"] == "SCHEDULED"
    with tx("payments.operator") as db:
        payments.cancel(db, cancelled["id"])
    next_day()
    with tx() as db:
        assert db.val("SELECT status FROM payments.payments WHERE id=%s", (p["id"],)) in ("ACCEPTED", "SETTLED")
        assert db.val("SELECT status FROM payments.payments WHERE id=%s", (cancelled["id"],)) == "CANCELLED"


def test_standing_order(tx, bank, external_iban, next_day):
    from bankpolski.services.payments.router import add_standing_order
    with tx("payments.operator") as db:
        o = add_standing_order(db, {"account_id": bank["klara_account"]["id"], "creditor_name": "Czynsz", "creditor_iban": external_iban(), "amount": D(70), "title": "czynsz", "frequency": "MONTHLY", "start_on": db.today + timedelta(1), "end_on": None})
    next_day()
    with tx() as db:
        assert db.val("SELECT count(*) FROM payments.payments WHERE standing_order_id=%s", (o["id"],)) == 1
        assert (db.val("SELECT next_run FROM payments.standing_orders WHERE id=%s", (o["id"],)) - db.today).days > 20


def test_direct_debit_and_return(tx, key):
    with tx("payments.operator") as db:
        m = db.need("SELECT * FROM payments.mandates WHERE status='ACTIVE' ORDER BY id LIMIT 1")
        with expect("MANDATE_INVALID"):
            payments.collect_direct_debit(db, m["reference"], m["max_amount"] + 1, "Prąd", key())
        p = payments.collect_direct_debit(db, m["reference"], D(80), "Prąd", key())
        payments.run_session(db, p["rail"])
        after = balance(db, m["account_id"])["balance"]
        r = payments.return_payment(db, p["id"], "MD06")
        assert r["status"] == "RETURNED" and balance(db, m["account_id"])["balance"] == after + 80


def test_salary_batch(tx, bank, approve, external_iban):
    content = f"nazwa;rachunek;kwota;tytul\nJan Próbny;{external_iban()};5200,00;Pensja\nEwa Próbna;{external_iban()};6100,50;Pensja"
    with tx("payments.operator") as db:
        account = db.val("SELECT a.id FROM core.accounts a JOIN core.account_balances b ON b.account_id=a.id WHERE product_code='BIZNES' AND a.customer_id<>%s ORDER BY b.balance DESC LIMIT 1", (bank["flota"],))
        b = payments.submit_batch(db, account, "SALARY", content)
        assert db.val("SELECT count(*) FROM payments.payments WHERE batch_id=%s", (b["id"],)) == 0  # nothing moves before approval
        with expect("DUPLICATE_FILE"):
            payments.submit_batch(db, account, "SALARY", content)
        with expect("FILE_INVALID"):
            payments.submit_batch(db, account, "SALARY", content.replace("5200,00", "abc"))
    approve("batch", b["id"], "payments.supervisor")
    with tx() as db:
        assert db.one("SELECT count(*) AS n, sum(amount) AS total FROM payments.payments WHERE batch_id=%s", (b["id"],)) == {"n": 2, "total": D("11300.50")}


def test_blik_code_works_once(tx, bank, external_iban, key):
    with tx("klient") as db:
        c = payments.issue_blik_code(db, bank["klara_account"]["id"], bank["klara"])
        assert re.fullmatch(r"\d{6}", c["code"])
        assert payments.redeem_blik_code(db, c["code"], "Sklep Testowy", external_iban(), D("19.99"), key())["rail"] == "BLIK"
        with expect("BLIK_CODE_INVALID"):
            payments.redeem_blik_code(db, c["code"], "Sklep Testowy", external_iban(), D("19.99"), key())


def test_foreign_currency_payment_converts(tx, bank, pay, key):
    a = bank["klara_account"]["id"]
    with tx() as db:
        before = balance(db, a)["balance"]
    p = pay("100", iban="DE89370400440532013000", currency="EUR", creditor_bic="TSTADEFFXXX")
    with tx() as db:
        assert p["rail"] == "SEPA" and p["debit_currency"] == "PLN" and balance(db, a)["balance"] == before - p["debit_amount"] - p["fee"]


def test_iso20022_message_and_elixir_record(pay, tx):
    p = pay("100.05", iban="DE89370400440532013000", currency="EUR", creditor_bic="TSTADEFFXXX")
    root = ET.fromstring(rails.pacs008(p, "SEPA", "CLRG"))
    ns = {"p": root.tag[1:].split("}")[0]}
    assert "pacs.008" in ns["p"]
    amount = root.find(".//p:IntrBkSttlmAmt", ns)
    assert D(amount.text) == D("100.05") and amount.get("Ccy") == "EUR"
    line = rails.elixir_line(pay("12.34"))
    assert line.startswith("110,") and ",1234," in line  # order type 110, amount in grosze


def test_incoming_payment_for_an_unknown_account_is_parked(tx, key):
    from bankpolski.shared.validators import own_iban
    with tx() as db:
        p = payments.receive(db, creditor_iban=own_iban(999_999_999), debtor_name="Nadawca", debtor_iban=None, amount=D(77), currency="PLN", title="x", rail="ELIXIR", key=key())
        assert p["failure_code"] == "UNALLOCATED"

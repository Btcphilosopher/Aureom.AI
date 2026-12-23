from datetime import timedelta
from decimal import Decimal as D

import psycopg
import pytest
from conftest import expect

from bankpolski.services.accounts import service as accounts
from bankpolski.shared.ledger import balance


def test_unverified_customer_cannot_open_an_account(tx, bank):
    with expect("KYC_REQUIRED"), tx("advisor") as db:
        accounts.open_account(db, bank["unverified"], "KONTO")


def test_database_refuses_verification_without_an_approved_review(tx, bank):
    """The rule 'never classify an unverified customer as compliant' holds even for direct SQL."""
    with pytest.raises(psycopg.Error) as err, tx() as db:
        db.exec("UPDATE crm.customers SET kyc_status='VERIFIED' WHERE id=%s", (bank["unverified"],))
    assert "KYC_EVIDENCE_MISSING" in str(err.value) or "permission denied" in str(err.value)


@pytest.mark.parametrize("product, currency", [("BIZNES", "PLN"), ("KONTO", "EUR"), ("KONTO_WALUTOWE", "PLN"), ("KARTA_KREDYTOWA", "PLN")])
def test_products_that_do_not_fit(tx, bank, product, currency):
    with expect("PRODUCT_NOT_AVAILABLE"), tx("advisor") as db:
        accounts.open_account(db, bank["klara"], product, currency)


def test_savings_interest_and_withholding_tax(tx, bank, next_day):
    """36,500 PLN at 2.5% earns 2.50 a day. The 19% tax is rounded up to a grosz (Tax Ordinance, art. 63)."""
    with tx("advisor") as db:
        a = accounts.open_account(db, bank["klara"], "OSZCZEDNOSCIOWE", funding_account_id=bank["klara_savings"]["id"], amount=D(36_500))["id"]
        start = db.today
    end = next_day(2)
    with tx() as db:
        days = (end - start).days
        accrued = db.val("SELECT sum(amount) FROM core.interest_accruals WHERE account_id=%s", (a,))
        assert accrued == D("2.5") * days
        if db.val("SELECT count(*) FROM core.interest_accruals WHERE account_id=%s AND capitalised_by IS NOT NULL", (a,)) == 0:
            r = accounts.capitalise(db, a)
            assert r["gross"] == D("2.50") * days and r["tax"] == (r["gross"] * D("0.19")).quantize(D("0.01"), rounding="ROUND_UP")
            assert balance(db, a)["balance"] == 36_500 + r["net"]


def test_term_deposit_lifecycle(tx, bank, next_day):
    main = bank["klara_savings"]["id"]
    with expect("BELOW_MINIMUM"), tx("advisor") as db:
        accounts.open_account(db, bank["klara"], "LOKATA_3M", funding_account_id=main, amount=D(999))
    with tx("advisor") as db:
        before = balance(db, main)["balance"]
        d = accounts.open_account(db, bank["klara"], "LOKATA_3M", funding_account_id=main, amount=D(5000))
        assert balance(db, main)["balance"] == before - 5000 and d["matures_on"] > db.today + timedelta(85)
        db.exec("UPDATE core.accounts SET matures_on=%s WHERE id=%s", (db.today + timedelta(1), d["id"]))  # shorten for the test
    next_day()
    with tx() as db:
        closed = db.one("SELECT status FROM core.accounts WHERE id=%s", (d["id"],))
        assert closed["status"] == "CLOSED" and balance(db, d["id"])["balance"] == 0
        assert balance(db, main)["balance"] > before  # capital and net interest are back


def test_breaking_a_deposit_forfeits_interest(tx, bank, next_day):
    main = bank["klara_savings"]["id"]
    with tx("advisor") as db:
        d = accounts.open_account(db, bank["klara"], "LOKATA_12M", funding_account_id=main, amount=D(8000))
    next_day()
    with tx("advisor") as db:
        before = balance(db, main)["balance"]
        accounts.close_account(db, d["id"], main)
        assert balance(db, main)["balance"] == before + 8000


def test_account_in_use_cannot_be_closed(tx, bank):
    with expect("ACCOUNT_IN_USE"), tx("advisor") as db:  # a card and standing orders depend on it
        accounts.close_account(db, bank["klara_account"]["id"], bank["klara_savings"]["id"])


def test_block_is_immediate_but_lifting_it_needs_a_second_person(tx, bank, approve):
    a = bank["other"]["id"]
    with tx("head.compliance") as db:
        accounts.restrict(db, a, True, False, "Postanowienie prokuratora")
    with tx() as db:
        assert db.val("SELECT block_debit FROM core.accounts WHERE id=%s", (a,))
    with tx("head.compliance") as db:
        r = accounts.restrict(db, a, False, False, "Uchylenie postanowienia")
        assert r["status"] == "PENDING" and db.val("SELECT block_debit FROM core.accounts WHERE id=%s", (a,))
    approver = "deputy.compliance"
    with tx(approver) as db:
        if not db.user.can("accounts.approve"):
            approver = "head.retail"
    approve("account", a, approver)
    with tx() as db:
        assert not db.val("SELECT block_debit FROM core.accounts WHERE id=%s", (a,))


def test_statement_matches_the_ledger(tx, bank):
    a = bank["klara_account"]["id"]
    with tx() as db:
        s = accounts.make_statement(db, a, db.today - timedelta(30), db.today)
        assert s["closing"] == balance(db, a)["balance"] == s["opening"] + s["credits"] - s["debits"]
        assert s["lines"][-1]["balance_after"] == s["closing"]
        mt940 = accounts.as_mt940(s)
        assert mt940.startswith(":20:") and ":62F:C" in mt940
        pl, en = accounts.as_csv(s, "pl"), accounts.as_csv(s, "en")
        assert "Data księgowania;" in pl and "Booking date," in en and f"{s['closing']}".replace(".", ",") in pl


def test_card_controls(tx, bank, key):
    with tx() as db:
        card = accounts.order_card(db, bank["klara_account"]["id"], bank["klara"])["id"]

        def use(amount, channel="POS"):
            return accounts.authorise_card(db, card, "Sklep", "5411", D(amount), channel, key())["decline_code"]
        assert use(10) == "CARD_NOT_ACTIVE"
        accounts.move_card(db, card, "activate")
        assert use(10) is None
        db.exec("UPDATE core.cards SET online_enabled=false, daily_limit=100 WHERE id=%s", (card,))
        assert use(10, "ONLINE") == "CHANNEL_DISABLED" and use(91) == "DAILY_LIMIT" and use(90) is None
        accounts.move_card(db, card, "freeze")
        assert use(1) == "CARD_NOT_ACTIVE"
        accounts.move_card(db, card, "block")
        with expect("INVALID_STATE"):
            accounts.move_card(db, card, "unfreeze")

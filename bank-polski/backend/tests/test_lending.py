from datetime import timedelta
from decimal import Decimal as D

import psycopg
import pytest
from conftest import expect

from bankpolski.services.lending import service as lending
from bankpolski.shared.ledger import balance


@pytest.fixture
def borrower(tx, bank):
    with tx() as db:
        return db.need("""SELECT c.id AS customer, a.id AS account FROM crm.customers c JOIN core.accounts a ON a.customer_id=c.id JOIN core.account_balances b ON b.account_id=a.id WHERE c.kind='INDIVIDUAL' AND a.product_code LIKE 'KONTO%%' AND a.currency='PLN'
            AND NOT EXISTS (SELECT 1 FROM lending.loans l WHERE l.customer_id=c.id) AND c.id<>%s AND NOT a.block_debit ORDER BY b.balance DESC LIMIT 1""", (bank["klara"],))


@pytest.fixture
def loan(tx, borrower, approve):
    def make(amount=D(12_000), term=24, product="PERSONAL", **kw):
        with tx("advisor") as db:
            a = lending.apply(db, {"customer_id": borrower["customer"], "product_code": product, "amount": amount, "term_months": term, "repayment_type": "ANNUITY", "settlement_account_id": borrower["account"], "purpose": "test", "monthly_income": D(15_000), **kw})
        with tx("credit.analyst") as db:
            s = lending.assess(db, a["id"])
            lending.submit_for_decision(db, a["id"])
        approve("application", a["id"], "credit.officer", *(["head.retail"] if s["recommendation"] != "APPROVE" else []))
        with tx("credit.officer") as db:
            return lending.disburse(db, a["id"])
    return make


def test_no_decision_without_a_human(tx, borrower):
    """The model recommends. Only an approval request decided by a person changes the status to APPROVED."""
    with tx("advisor") as db:
        a = lending.apply(db, {"customer_id": borrower["customer"], "product_code": "PERSONAL", "amount": D(5000), "term_months": 12, "repayment_type": "ANNUITY", "settlement_account_id": borrower["account"], "purpose": "test", "monthly_income": D(20_000)})
    with expect("NOT_ASSESSED"), tx("credit.analyst") as db:
        lending.submit_for_decision(db, a["id"])
    with tx("credit.analyst") as db:
        s = lending.assess(db, a["id"])
        assert s["recommendation"] in ("APPROVE", "REFER", "DECLINE") and s["factors"]
        assert db.val("SELECT status FROM lending.applications WHERE id=%s", (a["id"],)) == "ASSESSED"
    with expect("INVALID_STATE"), tx("credit.officer") as db:
        lending.disburse(db, a["id"])


def test_affordability_breach_is_explained(tx, borrower):
    with tx("advisor") as db:
        a = lending.apply(db, {"customer_id": borrower["customer"], "product_code": "PERSONAL", "amount": D(100_000), "term_months": 36, "repayment_type": "ANNUITY", "settlement_account_id": borrower["account"], "purpose": "test", "monthly_income": D(4_000)})
    with tx("credit.analyst") as db:
        s = lending.assess(db, a["id"])
        assert "DSTI_MAX" in [b["code"] for b in s["breaches"]] and s["recommendation"] != "APPROVE"


def test_mortgage_needs_collateral_within_ltv(tx, borrower):
    d = {"customer_id": borrower["customer"], "product_code": "MORTGAGE", "amount": D(300_000), "term_months": 300, "repayment_type": "ANNUITY", "settlement_account_id": borrower["account"], "purpose": "test", "monthly_income": D(20_000)}
    with expect("COLLATERAL_REQUIRED"), tx("advisor") as db:
        lending.apply(db, d)
    with tx("advisor") as db:
        a = lending.apply(db, {**d, "collateral_type": "RESIDENTIAL", "collateral_value": D(330_000)})
    with tx("credit.analyst") as db:
        assert "LTV_MAX" in [b["code"] for b in lending.assess(db, a["id"])["breaches"]]


def test_disbursement_and_first_instalment(tx, loan, borrower, next_day):
    with tx() as db:
        before = balance(db, borrower["account"])["balance"]
    x = loan()
    with tx() as db:
        assert balance(db, x["account_id"])["balance"] == 12_000
        assert balance(db, borrower["account"])["balance"] == before + 12_000 - 240  # 2% origination fee
        db.exec("UPDATE lending.schedule SET due_date=%s WHERE loan_id=%s AND no=1", (db.today + timedelta(1), x["id"]))
        first = db.one("SELECT principal, interest FROM lending.schedule WHERE loan_id=%s AND no=1", (x["id"],))
    next_day()
    with tx() as db:
        paid = db.one("SELECT status, paid_principal, paid_interest FROM lending.schedule WHERE loan_id=%s AND no=1", (x["id"],))
        assert paid == {"status": "PAID", "paid_principal": first["principal"], "paid_interest": first["interest"]}
        assert balance(db, x["account_id"])["balance"] == 12_000 - first["principal"]


def test_missed_instalment_moves_through_the_stages(tx, loan, borrower):
    x = loan(D(6000), 12)
    with tx() as db:
        for days, stage in ((0, 1), (31, 2), (91, 3)):
            db.exec("UPDATE lending.schedule SET due_date=%s WHERE loan_id=%s AND no=1", (db.today - timedelta(days), x["id"]))
            lending.update_arrears(db)
            assert db.one("SELECT stage, days_past_due FROM lending.loans WHERE id=%s", (x["id"],)) == {"stage": stage, "days_past_due": days}
        losses = {r["id"]: r for r in lending.expected_loss(db)}
        assert losses[x["id"]]["pd"] == 1 and losses[x["id"]]["ecl_pln"] > 1000
        db.exec("UPDATE lending.schedule SET due_date=%s WHERE loan_id=%s AND no=1", (db.today + timedelta(20), x["id"]))
        lending.update_arrears(db)


def test_partial_and_full_prepayment(tx, loan, key):
    x = loan(D(10_000), 12)
    with tx("credit.officer") as db:
        old = db.val("SELECT principal+interest FROM lending.schedule WHERE loan_id=%s AND no=2", (x["id"],))
        lending.prepay(db, x["id"], D(4000), key())
        rows = db.one("SELECT sum(principal-paid_principal) AS p, count(*) AS n FROM lending.schedule WHERE loan_id=%s AND status='DUE'", (x["id"],))
        assert rows == {"p": 6000, "n": 12} and balance(db, x["account_id"])["balance"] == 6000
        assert db.val("SELECT principal+interest FROM lending.schedule WHERE loan_id=%s AND no=2", (x["id"],)) < old
        with expect("LOAN_OVERPAYMENT"):
            lending.prepay(db, x["id"], D(6001), key())
        r = lending.prepay(db, x["id"], None, key())
        assert r["full"] and balance(db, x["account_id"])["balance"] == 0
        assert db.val("SELECT status FROM lending.loans WHERE id=%s", (x["id"],)) == "REPAID"


def test_loan_account_cannot_be_overdrawn_beyond_its_limit(tx, loan, borrower, key):
    from bankpolski.shared.ledger import cr, dr, post
    x = loan(D(3000), 12)
    with expect("CREDIT_LIMIT_EXCEEDED"), tx() as db:
        post(db, "TEST", "x", [dr(x["account_id"], D(1), "PLN"), cr(borrower["account"], D(1), "PLN")], key())


def test_write_off_needs_approval_and_a_default(tx, loan, approve):
    x = loan(D(4000), 12)
    with expect("INVALID_STATE"), tx("credit.officer") as db:
        lending.request_write_off(db, x["id"], "too early")
    with tx() as db:
        db.exec("UPDATE lending.schedule SET due_date=%s WHERE loan_id=%s AND no=1", (db.today - timedelta(120), x["id"]))
        lending.update_arrears(db)
        lending.provision(db)
    with tx("credit.officer") as db:
        lending.request_write_off(db, x["id"], "Upadłość konsumencka")
        assert balance(db, x["account_id"])["balance"] == 4000
    with tx() as db:
        needed = db.one("SELECT permission, required FROM iam.approval_requests WHERE entity_type='loan' AND entity_id=%s AND status='PENDING'", (str(x["id"]),))
    voters = [u for u in ("cro", "cfo", "ceo", "head.retail") if _can(tx, u, needed["permission"])][: needed["required"]]
    approve("loan", x["id"], *voters)
    with tx() as db:
        assert balance(db, x["account_id"])["balance"] == 0 and db.val("SELECT status FROM lending.loans WHERE id=%s", (x["id"],)) == "WRITTEN_OFF"


def _can(tx, username, permission):
    with tx(username) as db:
        return db.user.can(permission)


def test_database_blocks_self_approval(tx, borrower):
    with tx("advisor") as db:
        r = db.one("SELECT id, requested_by FROM iam.approval_requests WHERE status='PENDING' LIMIT 1")
    with pytest.raises(psycopg.Error) as err, tx() as db:
        db.exec("INSERT INTO iam.approval_votes(request_id, user_id, decision) VALUES (%s,%s,'APPROVE')", (r["id"], r["requested_by"]))
    assert "FOUR_EYES" in str(err.value)


def test_production_has_no_invented_credit_history(monkeypatch):
    from bankpolski.services.lending import assessment
    from bankpolski.shared.config import Settings
    assert assessment.bureau().history({"number": "K1"})["source"] == "SIMULATED"
    monkeypatch.setattr(assessment, "settings", lambda: Settings.model_construct(env="production"))
    with expect("BUREAU_NOT_CONFIGURED"):
        assessment.bureau()

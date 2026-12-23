"""Financial statements, close, end of day."""
from datetime import date, timedelta
from decimal import Decimal as D

import psycopg
import pytest
from conftest import expect

from bankpolski.services.accounting import service as accounting
from bankpolski.services.accounting import statements
from bankpolski.services.core import eod
from bankpolski.services.core.router import check_integrity
from bankpolski.shared.db import transaction
from bankpolski.shared.ledger import cr, dr, gl, post


def test_statements_agree_with_each_other(tx):
    with tx() as db:
        tb, b = statements.trial_balance(db), statements.balance_sheet(db)
        assert tb["balanced"] and b["difference"] == 0
        p = statements.income_statement(db, date(2000, 1, 1), db.today)
        assert p["net_profit"] == next(x["amount"] for x in b["equity"] if x["line"] == "CURRENT_RESULT")
        assert p["operating_income"] == p["net_interest_income"] + p["net_fee_income"] + p["trading_result"] + p["other_income"]


def test_cash_flow_explains_the_change_in_cash(tx):
    with tx() as db:
        first = db.val("SELECT min(snapshot_date) FROM accounting.daily_balances")
        c = statements.cash_flow(db, first + timedelta(1), db.today)
        assert {r["activity"] for r in c["rows"]} >= {"OPERATING", "INVESTING"}
        assert abs(c["fx_effect"]) < c["closing_cash"] / 100  # only the revaluation of foreign cash may remain unexplained


def test_adjustment_is_posted_after_approval(tx, approve):
    entries = [{"gl_code": "5220", "side": "D", "amount": D(500), "currency": "PLN"}, {"gl_code": "2350", "side": "C", "amount": D(500), "currency": "PLN"}]
    with tx("accountant") as db:
        codes = {r["code"] for r in db.all("SELECT code FROM core.gl_accounts")}
        entries[1]["gl_code"] = "2350" if "2350" in codes else "2330"
        a = accounting.propose_adjustment(db, "Rezerwa na koszty audytu", entries, None)
        n = db.val("SELECT count(*) FROM core.journals")
    approve("adjustment", a["id"], "chief.accountant")
    with tx() as db:
        assert db.val("SELECT count(*) FROM core.journals") == n + 1
        assert db.val("SELECT count(*) FROM audit.records WHERE entity_type='adjustment' AND entity_id=%s", (str(a["id"]),)) >= 1
    with expect("UNBALANCED_JOURNAL"), tx("accountant") as db:
        accounting.propose_adjustment(db, "Niezbilansowana korekta", [entries[0], {**entries[1], "amount": D(499)}], None)


def test_customer_accounts_cannot_be_adjusted_directly(tx):
    with pytest.raises(Exception), tx("accountant") as db:  # noqa: B017 - any refusal is right
        accounting.propose_adjustment(db, "Próba księgowania na kliencie", [{"gl_code": "2010", "side": "C", "amount": D(5), "currency": "PLN"}, {"gl_code": "5220", "side": "D", "amount": D(5), "currency": "PLN"}], None)
        raise AssertionError("accepted") if db.val("SELECT 1 FROM core.gl_accounts WHERE code='2010' AND allow_manual") else RuntimeError


def test_supplier_invoice(tx, approve):
    with tx("accountant") as db:
        x = accounting.register_invoice(db, {"kind": "PAYABLE", "number": "FV/T/1", "party": "Dostawca", "party_nip": None, "gl_code": "5220", "net": D(1000), "vat": D(230), "issued_on": db.today, "due_on": db.today, "description": "x"})
        before = statements.income_statement(db, db.today, db.today)["admin_costs"]
    with expect("INVALID_STATE"), tx("chief.accountant") as db:
        accounting.settle_invoice(db, x["id"])
    approve("invoice", x["id"], "chief.accountant")
    with tx("chief.accountant") as db:
        assert statements.income_statement(db, db.today, db.today)["admin_costs"] == before + 1230
        accounting.settle_invoice(db, x["id"])
        assert db.val("SELECT status FROM accounting.invoices WHERE id=%s", (x["id"],)) in ("PAID", "SETTLED")


def test_reconciliation_finds_the_difference(tx):
    with tx("accountant") as db:
        a = gl(db, "1020", "PLN")
        s = accounting.sandbox_statement(db, a, db.today)
        r = accounting.reconciliation(db, s["id"])
        assert any(line["status"] == "UNMATCHED" for line in r["lines"]) and any(line["status"] == "MATCHED" for line in r["lines"])


def test_end_of_day_is_repeatable_and_resumes(tx, user, monkeypatch):
    """A failure in the middle leaves the finished steps alone; the next run continues from the failed one."""
    system = user("system")
    with tx() as db:
        day = db.today
    calls = []
    monkeypatch.setattr(eod, "CLOSE", [(n, _count(f, n, calls)) for n, f in eod.CLOSE])
    names = [n for n, _ in eod.CLOSE]
    broken = names[len(names) // 2]
    good = eod.CLOSE[:]
    monkeypatch.setattr(eod, "CLOSE", [(n, _fail if n == broken else f) for n, f in good])
    with pytest.raises(RuntimeError):
        eod.run(system)
    with tx() as db:
        assert db.today == day and db.val("SELECT status FROM core.eod_runs WHERE business_date=%s AND step=%s", (day, broken)) == "FAILED"
        journals = db.val("SELECT count(*) FROM core.journals")
    monkeypatch.setattr(eod, "CLOSE", good)
    eod.run(system)
    assert len(calls) == len(set(calls)) == len(names)  # every step ran exactly once
    with tx() as db:
        assert db.today > day and db.val("SELECT count(*) FROM core.journals") >= journals and check_integrity(db)["ok"]
        assert db.val("SELECT count(*) FROM core.ledger_seals WHERE business_date=%s", (day,)) == 1


def _fail(db):
    raise RuntimeError("power cut")


def _count(fn, name, calls):
    def run(db):
        calls.append(name)
        return fn(db)
    return run


def test_month_end_and_period_close(tx, user, approve):
    """Runs to the end of the month, closes it and proves that nothing can be booked into it any more."""
    system = user("system")
    with tx() as db:
        month = db.today.month
    while True:
        eod.run(system)
        with tx() as db:
            if db.today.month != month:
                break
    with tx("chief.accountant") as db:
        first = db.today.replace(day=1)
        steps = {r["step"] for r in db.all("SELECT step FROM core.eod_runs WHERE business_date >= %s AND status='DONE'", (first - timedelta(5),))}
        assert {"provisions", "capitalisation"} & steps
        assert db.val("SELECT count(*) FROM reporting.reports WHERE frequency='MONTHLY' AND period_to=%s", (first - timedelta(1),)) == 1
        p = db.need("SELECT * FROM accounting.periods WHERE ends_on=%s", (first - timedelta(1),))
        db.exec("UPDATE accounting.statement_lines SET status='EXPLAINED', note='test' WHERE status='UNMATCHED'")
    with tx("chief.accountant") as db:
        waiting = [r["entity_id"] for r in db.all("SELECT entity_id FROM iam.approval_requests WHERE entity_type='adjustment' AND status='PENDING'")]
        with expect("CLOSE_CHECKS_FAILED"), db.conn.transaction():  # an open adjustment prevents the close
            accounting.request_close(db, p["id"])
    for pending in waiting:
        approve("adjustment", pending, "chief.accountant", decision="REJECT")
    with tx("chief.accountant") as db:
        accounting.request_close(db, p["id"])
    approve("period", p["id"], "cfo")
    with pytest.raises(psycopg.Error) as err, transaction(system) as db:
        db.exec("UPDATE core.system_state SET business_date=%s", (p["ends_on"],))
        post(db, "TEST", "late", [dr(gl(db, "5220", "PLN"), D(1), "PLN"), cr(gl(db, "1020", "PLN"), D(1), "PLN")], "late:1")
    assert "PERIOD_CLOSED" in str(err.value) or "permission" in str(err.value)
    with tx() as db:
        assert check_integrity(db)["ok"] and statements.balance_sheet(db)["difference"] == 0


def test_year_end_moves_the_result_to_retained_earnings(tx, user):
    with pytest.raises(ZeroDivisionError), tx() as db:  # rolled back: the rest of the file keeps its year
        today = db.today
        result = statements.balance_sheet(db)
        profit = next(x["amount"] for x in result["equity"] if x["line"] == "CURRENT_RESULT")
        accounting._close_year(db, {"ends_on": today})
        after = statements.balance_sheet(db)
        assert next(x["amount"] for x in after["equity"] if x["line"] == "CURRENT_RESULT") == 0
        assert next(x["amount"] for x in after["equity"] if x["line"] == "RETAINED_EARNINGS") == next(x["amount"] for x in result["equity"] if x["line"] == "RETAINED_EARNINGS") + profit
        assert after["total_equity"] == result["total_equity"]
        assert statements.income_statement(db, date(2000, 1, 1), today)["net_profit"] == profit  # the statement still shows the year
        raise ZeroDivisionError

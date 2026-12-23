"""Foreign exchange, investments, treasury and risk."""
from datetime import timedelta
from decimal import Decimal as D

import pytest
from conftest import expect

from bankpolski.services.accounting import statements
from bankpolski.services.fx import service as fx
from bankpolski.services.investments import service as invest
from bankpolski.services.risk import engine
from bankpolski.services.treasury import service as treasury
from bankpolski.shared.calendar import next_business_day
from bankpolski.shared.ledger import balance


# ── foreign exchange ──
def test_customer_pays_the_margin_in_both_directions(tx):
    with tx() as db:
        mid = db.val("SELECT fx.mid('EUR', core.business_date())")
        buy = fx.convert(db, "PLN", "EUR", buy_amount=D(1000))["sell_amount"] / 1000
        sell = fx.convert(db, "EUR", "PLN", sell_amount=D(1000))["buy_amount"] / 1000
        assert sell < mid < buy
        dealer = fx.convert(db, "PLN", "EUR", buy_amount=D(1000), side="treasury")["sell_amount"] / 1000
        assert mid <= dealer < buy


@pytest.mark.parametrize("currency", ["EUR", "USD", "GBP", "CHF", "JPY", "SEK", "NOK", "DKK"])
def test_every_currency_converts_and_a_round_trip_loses_money(tx, currency):
    with tx() as db:
        there = fx.convert(db, "PLN", currency, sell_amount=D(10_000))["buy_amount"]
        back = fx.convert(db, currency, "PLN", sell_amount=there)["buy_amount"]
        assert D(9_000) < back < D(10_000)
        cross = fx.convert(db, currency, "EUR" if currency != "EUR" else "USD", sell_amount=there)
        assert cross["buy_amount"] > 0


def test_quote_is_firm_single_use_and_expires(tx, bank):
    a, e = bank["klara_account"]["id"], bank["klara_eur"]["id"]
    with tx("klient") as db:
        q = fx.quote(db, "PLN", "EUR", buy_amount=D(50))
        before = balance(db, a)["balance"], balance(db, e)["balance"]
        d = fx.execute_quote(db, q["id"], a, e, bank["klara"])
        assert balance(db, a)["balance"] == before[0] - q["sell_amount"] and balance(db, e)["balance"] == before[1] + 50 and d["margin_pln"] > 0
    with tx("klient") as db:  # a repeated request returns the deal already made and moves nothing
        after = balance(db, a)["balance"]
        assert fx.execute_quote(db, q["id"], a, e, bank["klara"])["id"] == d["id"] and balance(db, a)["balance"] == after
        q = fx.quote(db, "PLN", "EUR", buy_amount=D(50))
        db.exec("UPDATE fx.quotes SET expires_at=now()-interval '1 second' WHERE id=%s", (q["id"],))
    with expect("QUOTE_EXPIRED"), tx("klient") as db:
        fx.execute_quote(db, q["id"], a, e, bank["klara"])


def test_someone_elses_accounts_cannot_be_used(tx, bank):
    with tx("klient") as db:
        q = fx.quote(db, "PLN", "EUR", buy_amount=D(5))
    with expect("ACCOUNT_NOT_FOUND"), tx("klient") as db:
        fx.execute_quote(db, q["id"], bank["other"]["id"], bank["klara_eur"]["id"], bank["klara"])


def test_forward_follows_interest_parity(tx):
    """Złoty rates are above euro rates, so euro trades at a forward premium."""
    with tx() as db:
        spot, far = db.val("SELECT fx.mid('EUR', core.business_date())"), fx.forward_rate(db, "EUR", "PLN", db.today + timedelta(365))
        assert D("0.97") * spot < far < D("1.08") * spot
        assert fx.forward_rate(db, "EUR", "PLN", db.today + timedelta(365)) > fx.forward_rate(db, "EUR", "PLN", db.today + timedelta(30))


def test_revaluing_twice_finds_nothing_the_second_time(tx):
    with tx() as db:
        fx.revalue(db)
        r = fx.revalue(db)
        assert abs(D(r["result_pln"])) < D("0.05")


# ── investments ──
def _security(db, prefix):
    return db.need("SELECT id FROM invest.securities WHERE ticker LIKE %s ORDER BY id LIMIT 1", (prefix + "%",))["id"]


def test_trade_moves_cash_and_position_only_after_approval(tx, approve):
    with tx("invest.analyst") as db:
        pf, sec = db.val("SELECT id FROM invest.portfolios WHERE code='TRD'"), _security(db, "SUD")
        held = {p["id"]: p["quantity"] for p in invest.positions(db, pf)}.get(sec, 0)
        t = invest.propose_trade(db, pf, sec, "BUY", D(100), None)
        assert {p["id"]: p["quantity"] for p in invest.positions(db, pf)}.get(sec, 0) == held
    approve("trade", t["id"], "head.treasury")
    with tx("invest.analyst") as db:
        assert {p["id"]: p["quantity"] for p in invest.positions(db, pf)}[sec] == held + 100
        with expect("INSUFFICIENT_POSITION"):
            invest.propose_trade(db, pf, sec, "SELL", D(10) ** 9, None)


def test_book_value_equals_ledger(tx):
    """Portfolio valuation (invest) and the general ledger (core) are kept by different code and must agree."""
    with tx() as db:
        invest.revalue(db)
        gl = db.val("""SELECT sum(b.debit_total-b.credit_total) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code IN ('1310','1320','1330','1390') AND a.currency='PLN'""")
        assert gl == sum(p["market_value"] for p in invest.positions(db))


def test_bond_issue_is_allocated_pro_rata(tx, bank, approve):
    with tx("invest.analyst") as db:
        firms = db.all("SELECT c.id, a.id AS account FROM crm.customers c JOIN core.accounts a ON a.customer_id=c.id AND a.product_code='BIZNES' JOIN core.account_balances b ON b.account_id=a.id WHERE c.kind='COMPANY' ORDER BY b.available DESC LIMIT 3")
        i = invest.create_issuance(db, {"issuer_id": firms[2]["id"], "name": "Test 3Y", "currency": "PLN", "target": D(200_000), "face_value": D(1000), "coupon": D("0.07"), "term_years": 3, "fee_pct": D("0.01")})
        invest.place_order(db, i["id"], firms[0]["account"], D(300_000), D("0.065"))
        invest.place_order(db, i["id"], firms[1]["account"], D(100_000), None)
        r = invest.allocate(db, i["id"])
        assert r["cover"] == 2
        before = balance(db, firms[2]["account"])["balance"]
    approve("issuance", i["id"], "head.treasury")
    with tx() as db:
        rows = [r["allocated"] for r in db.all("SELECT allocated FROM invest.orders WHERE issuance_id=%s ORDER BY id", (i["id"],))]
        assert sum(rows) == 200_000 and rows == [150_000, 50_000]
        assert balance(db, firms[2]["account"])["balance"] == before + 198_000  # less the 1% fee


# ── treasury ──
def _deal(db, **kw):
    cp = db.need("SELECT id FROM treasury.counterparties WHERE name LIKE 'Musterbank%%'")["id"]
    return {"kind": "MM_PLACEMENT", "counterparty_id": cp, "currency": "PLN", "notional": D(3_650_000), "rate": D("0.04"), "start_date": db.today, "maturity_date": next_business_day(db.today), "floating_index": None, "pay_fixed": None, **kw}


def test_placement_earns_interest_and_returns(tx, approve, next_day):
    with tx("dealer") as db:
        d = treasury.propose(db, _deal(db))
        days = (d["maturity_date"] - d["start_date"]).days
        nbp = treasury.nostro(db, "PLN")

    def cash(db):
        return db.val("SELECT sum(debit_total-credit_total) FROM core.balances WHERE account_id=%s", (nbp,))
    approve("treasury_deal", d["id"], "head.treasury")
    next_day()
    with tx() as db:
        assert db.val("SELECT status FROM treasury.deals WHERE id=%s", (d["id"],)) == "MATURED"
        got = db.val("SELECT sum(e.amount) FROM core.entries e JOIN core.journals j ON j.id=e.journal_id WHERE e.account_id=%s AND e.side='D' AND j.reference=%s", (nbp, d["reference"]))
        assert got == 3_650_000 + 400 * days  # 4% on 3.65m = 400 a day


def test_counterparty_limit(tx):
    with expect("LIMIT_BREACH"), tx("dealer") as db:
        treasury.propose(db, _deal(db, notional=D(900_000_000)))


def test_maturity_ladder_covers_the_balance_sheet(tx):
    with tx() as db:
        lad = treasury.ladder(db, behavioural=False)
        assert [r["bucket"] for r in lad["rows"]][:4] == ["OVERNIGHT", "D7", "D30", "D90"] and len(lad["rows"]) >= 8
        run = D(0)
        for r in lad["rows"]:
            run += D(r["gap"])
            assert abs(D(r["cumulative"]) - run) < 1


# ── risk ──
def test_capital_and_liquidity_ratios_recompute(tx):
    with tx() as db:
        c = engine.capital(db)
        assert abs(c["total_capital_ratio"] - c["own_funds"] / c["rwa_total"]) < 1e-5
        assert abs(sum(float(x["rwa"]) for x in c["by_class"]) + c["rwa_operational"] - c["rwa_total"]) / c["rwa_total"] < 0.35  # market risk makes up the rest
        q = engine.liquidity(db)
        assert abs(float(q["lcr"]) - float(q["hqla"]) / float(q["net_outflow"])) < 0.01


def test_stress_moves_in_the_right_direction(tx):
    base = {"rate_bp": 0, "fx_pct": 0, "equity_pct": 0, "pd_multiplier": 1, "property_pct": 0, "deposit_runoff_pct": 0}
    with tx() as db:
        none = engine.stress(db, base)
        assert abs(none["total"]) < 0.01 and none["lcr_after"] == none["lcr_before"]
        bad = engine.stress(db, {**base, "pd_multiplier": 3, "property_pct": -30, "equity_pct": -40, "deposit_runoff_pct": 20})
        effects = {e["effect"]: e["amount"] for e in bad["effects"]}
        assert effects["CREDIT_LOSSES"] < 0 and effects["EQUITY_REVALUATION"] < 0 and bad["capital_ratio_after"] < bad["capital_ratio_before"] and bad["lcr_after"] < bad["lcr_before"]
        assert {e["effect"]: e["amount"] for e in engine.stress(db, {**base, "rate_bp": 200})["effects"]}["BOND_REVALUATION"] < 0


def test_certain_default_costs_the_loss_given_default(tx):
    """Severe scenarios push the probability of default to 100%; a stage 2 loan then loses LGD x EAD, not more."""
    from bankpolski.services.lending import service as lending
    with tx() as db:
        loan = db.val("SELECT min(id) FROM lending.loans WHERE status='ACTIVE' AND stage=1")
        db.exec("UPDATE lending.loans SET stage=2 WHERE id=%s", (loan,))
        row = next(r for r in lending.expected_loss(db, 10_000) if r["id"] == loan)
        assert row["pd"] == 1 and abs(row["ecl"] - row["ead"] * row["lgd"]) < 1
        db.exec("UPDATE lending.loans SET stage=1 WHERE id=%s", (loan,))


def test_var_scales(tx):
    with tx() as db:
        a, b = engine.value_at_risk(db, 0.95, 1), engine.value_at_risk(db, 0.99, 10)
        assert 0 < a["var_1d"] <= b["var_1d"] and b["expected_shortfall_1d"] >= b["var_1d"] and abs(b["var_10d"] / b["var_1d"] - 10 ** 0.5) < 0.01


def test_every_limit_is_evaluated(tx):
    with tx() as db:
        assert {x["status"] for x in engine.limits(db)} <= {"OK", "WARNING", "BREACH"}
        assert statements.balance_sheet(db)["difference"] == 0

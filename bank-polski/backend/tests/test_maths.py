"""Pure calculations compared with independent formulas and published values."""
import random
from datetime import date
from decimal import Decimal as D

import pytest
from conftest import expect

from bankpolski.services.investments import bondmath
from bankpolski.services.lending import amortisation as am
from bankpolski.shared.calendar import add_months, is_business_day, next_business_day
from bankpolski.shared.validators import make_iban, normalise_iban, sort_code, validate_nip, validate_pesel

START = date(2026, 1, 31)


def test_annuity_known_value():
    # 300,000 at 7.5% over 25 years: textbook instalment 2,216.97
    assert am.annuity(D(300_000), D("0.075"), 300) == D("2216.97")
    assert am.annuity(D(1200), D(0), 12) == D("100.00")


@pytest.mark.parametrize("kind", ["ANNUITY", "DECREASING", "BULLET"])
def test_schedules_always_repay_exactly_the_principal(kind):
    rng = random.Random(1)
    for _ in range(150):
        amount, months = D(rng.randint(100_00, 5_000_000_00)) / 100, rng.randint(1, 420)
        grace = rng.randint(0, min(6, months - 1))
        rows = am.schedule(amount, D(rng.randint(0, 2500)) / 10000, months, kind, START, grace)
        assert len(rows) == months and sum(r["principal"] for r in rows) == amount and rows[-1]["closing"] == 0
        assert all(r["principal"] >= 0 and r["interest"] >= 0 for r in rows)
        assert all(a["closing"] == b["opening"] for a, b in zip(rows, rows[1:], strict=False))


def test_schedule_shapes():
    equal = am.schedule(D(100_000), D("0.08"), 60, "ANNUITY", START)
    assert max(r["total"] for r in equal[:-1]) == min(r["total"] for r in equal[:-1])
    falling = am.schedule(D(100_000), D("0.08"), 60, "DECREASING", START)
    assert all(a["total"] > b["total"] for a, b in zip(falling, falling[1:-1], strict=False))
    assert am.summary(falling)["total_interest"] < am.summary(equal)["total_interest"]
    # interest of a decreasing schedule has a closed form: P·r/12·(n+1)/2
    assert abs(am.summary(falling)["total_interest"] - D(100_000) * D("0.08") / 12 * D(61) / 2) < 1
    assert equal[0]["due_date"] == date(2026, 2, 28) and equal[1]["due_date"] == date(2026, 3, 31)  # month end is kept


def test_apr():
    rows = am.schedule(D(10_000), D("0.12"), 12, "ANNUITY", START)
    assert abs(float(am.apr(D(10_000), D(0), rows)) - (1.01 ** 12 - 1)) < 0.001
    assert am.apr(D(10_000), D(200), rows) > am.apr(D(10_000), D(0), rows)


def test_mortgage_calculator_scenarios():
    r = am.mortgage(D(700_000), D(140_000), 25, D("0.045"), D("0.02"), "ANNUITY", START, D(16_000), D(500))
    assert r["principal"] == 560_000 and r["ltv"] == D("0.8")
    payments = [s["first_instalment"] for s in sorted(r["scenarios"], key=lambda s: s["rate"])]
    assert payments == sorted(payments) and len(payments) >= 3


def test_bond_at_par_and_inverse():
    settle, maturity = date(2026, 6, 15), date(2031, 6, 15)
    p = bondmath.price(settle, maturity, 0.05, 1, 0.05)
    assert abs(p["clean"] - 100) < 1e-6 and abs(p["accrued"]) < 1e-9
    # modified duration of a 5-year 5% annual par bond = 4.3295, convexity = 23.94
    assert abs(p["modified"] - 4.3295) < 1e-3 and abs(p["convexity"] - 23.94) < 0.05
    for y in (0.001, 0.03, 0.09, 0.15):
        for freq in (1, 2, 4):
            clean = bondmath.price(date(2026, 3, 9), maturity, 0.045, freq, y)["clean"]
            assert abs(bondmath.yield_to_maturity(date(2026, 3, 9), maturity, 0.045, freq, clean) - y) < 1e-6


def test_duration_predicts_price_change():
    a = (date(2026, 3, 9), date(2036, 10, 25), 0.055, 2)
    base, up = bondmath.price(*a, 0.05), bondmath.price(*a, 0.06)
    estimate = base["dirty"] * (-base["modified"] * .01 + .5 * base["convexity"] * .0001)
    assert abs(up["dirty"] - base["dirty"] - estimate) < 0.03


def test_zero_coupon_bill():
    p = bondmath.price(date(2026, 1, 1), date(2027, 1, 1), 0, 0, 0.05)
    assert abs(p["dirty"] - 100 / 1.05) < 0.02 and p["accrued"] == 0


def test_business_calendar():
    assert not is_business_day(date(2026, 4, 6))   # Easter Monday
    assert not is_business_day(date(2026, 6, 4))   # Corpus Christi
    assert not is_business_day(date(2026, 12, 24))  # public holiday since 2025
    assert not is_business_day(date(2026, 8, 15)) and is_business_day(date(2026, 8, 17))
    assert next_business_day(date(2026, 4, 30)) == date(2026, 5, 4)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29) and add_months(date(2026, 1, 31), 13) == date(2027, 2, 28)


def test_identifiers():
    iban = make_iban(sort_code("9990001"), "1" * 16)
    assert normalise_iban(iban[2:]) == iban == normalise_iban(" ".join(iban[i:i + 4] for i in range(0, 28, 4)))
    assert validate_nip("526-000-12-46") == "5260001246" and validate_pesel("44051401359") == "44051401359"
    for i in (4, 9, 20, 27):  # any single wrong digit is caught
        with expect("INVALID_IBAN"):
            normalise_iban(iban[:i] + str((int(iban[i]) + 1) % 10) + iban[i + 1:])
    with expect("INVALID_PESEL"):
        validate_pesel("44051401358")
    with expect("INVALID_NIP"):
        validate_nip("5260001247")

"""Closing the business day and opening the next one.

Each step runs in its own transaction and is recorded in core.eod_runs in that same transaction, so a run that stops half-way
continues where it stopped and no step is ever applied twice.
"""
import logging

from psycopg.types.json import Json

from ...shared.calendar import next_business_day
from ...shared.db import Db, transaction
from ..accounting import service as accounting
from ..accounting import statements
from ..accounts import service as accounts
from ..compliance import service as compliance
from ..corporate import service as corporate
from ..fx import service as fx
from ..investments import service as investments
from ..lending import service as lending
from ..payments import service as payments
from ..reporting import service as reporting
from ..treasury import service as treasury
from . import market

log = logging.getLogger("bankpolski.eod")


def is_month_end(db: Db) -> bool:
    return next_business_day(db.today).month != db.today.month


def _roll(db: Db) -> dict:
    """Snapshot, seal and change of date happen under the ledger's exclusive lock: no journal can fall between them."""
    db.exec("SELECT pg_advisory_xact_lock(7001)")
    statements.snapshot(db)
    seal = db.one("SELECT * FROM core.seal_ledger()")
    following = next_business_day(db.today)
    accounting.ensure_period(db, db.today)
    accounting.ensure_period(db, following)
    db.exec("UPDATE core.system_state SET business_date=%s, phase='OPEN', updated_at=now()", (following,))
    return {"seal": seal["seal_hash"] if seal and seal["id"] else None, "journals": seal["journal_count"] if seal and seal["id"] else 0, "next": following}


CLOSE = [
    ("clearing", lambda db: [payments.run_session(db, r) for r in ("ELIXIR", "SEPA", "SWIFT")]),
    ("cards", accounts.settle_cards),
    ("deposit_interest", lambda db: accounts.accrue_deposits(db, next_business_day(db.today))),
    ("card_interest", lambda db: accounts.accrue_credit_cards(db, next_business_day(db.today))),
    ("loan_interest", lambda db: lending.accrue_interest(db, next_business_day(db.today))),
    ("treasury_interest", lambda db: treasury.accrue(db, next_business_day(db.today))),
    ("securities", lambda db: investments.accrue(db, next_business_day(db.today))),
    ("securities_valuation", investments.revalue),
    ("derivatives_valuation", treasury.revalue_swaps),
    ("arrears", lending.update_arrears),
    ("trade_finance", corporate.expire_due),
    ("kyc_expiry", lambda db: {"expired": compliance.expire_reviews(db)}),
]
MONTH_END = [
    ("fees", accounts.monthly_fees),
    ("capitalisation", accounts.capitalise_all),
    ("card_charges", accounts.charge_card_interest),
    ("facility_interest", lending.charge_facilities),
    ("provisions", lending.provision),
]
FINAL = [("fx_revaluation", fx.revalue)]
MONTH_COSTS = [("bank_costs", accounting.month_end_costs)]
OPEN = [
    ("reports", reporting.automated),
    ("fx_rates", lambda db: fx.load_rates(db, db.today)),
    ("market_data", lambda db: market.simulate(db, db.today)),
    ("deposit_maturities", accounts.mature_deposits),
    ("treasury_maturities", treasury.mature),
    ("fx_forwards", fx.settle_forwards),
    ("reprice", lending.reprice),
    ("standing_orders", payments.run_standing_orders),
    ("scheduled_payments", payments.run_scheduled),
    ("instalments", lending.collect_due),
    ("arrears_opening", lending.update_arrears),
]


def _step(user, name: str, fn) -> dict:
    try:
        with transaction(user, "core") as db:
            db.exec("SET LOCAL statement_timeout = '30min'")
            db.exec("SELECT pg_advisory_xact_lock(7003)")
            done = db.one("SELECT status FROM core.eod_runs WHERE business_date=%s AND step=%s", (db.today, name))
            if done and done["status"] == "DONE":
                return {"step": name, "status": "ALREADY_DONE"}
            day = db.today
            result = fn(db)
            db.exec("""INSERT INTO core.eod_runs(business_date, step, status, result, finished_at) VALUES (%s,%s,'DONE',%s,clock_timestamp())
                ON CONFLICT (business_date, step) DO UPDATE SET status='DONE', result=EXCLUDED.result, finished_at=EXCLUDED.finished_at""", (day, name, Json(result if isinstance(result, (dict, list)) else {})))
            return {"step": name, "status": "DONE", "result": result}
    except Exception as exc:
        log.exception("end-of-day step %s failed", name)
        with transaction(user, "core") as db:
            db.exec("""INSERT INTO core.eod_runs(business_date, step, status, result, finished_at) VALUES (%s,%s,'FAILED',%s,clock_timestamp())
                ON CONFLICT (business_date, step) DO UPDATE SET status='FAILED', result=EXCLUDED.result, finished_at=EXCLUDED.finished_at""", (db.today, name, Json({"error": str(exc)[:500]})))
            db.audit("eod.step_failed", "eod", str(db.today), step=name)
        raise


def open_day(user) -> list[dict]:
    return [_step(user, name, fn) for name, fn in OPEN]


def close_day(user) -> list[dict]:
    with transaction(user, "core") as db:
        db.exec("UPDATE core.system_state SET phase='END_OF_DAY', updated_at=now()")
        month = is_month_end(db)
    steps = CLOSE + (MONTH_END if month else []) + FINAL + (MONTH_COSTS if month else []) + [("roll", _roll)]
    return [_step(user, name, fn) for name, fn in steps]


def run(user) -> dict:
    """Finish an opening that was interrupted, otherwise close today and open the next business day."""
    with transaction(user, "core") as db:
        day = db.today
        opened = {r["step"] for r in db.all("SELECT step FROM core.eod_runs WHERE business_date=%s AND status='DONE'", (day,))}
        db.audit("eod.started", "eod", str(day))
    if opened and not {name for name, _ in OPEN} <= opened:
        return {"resumed": True, "business_date": day, "steps": open_day(user)}
    steps = close_day(user) + open_day(user)
    with transaction(user, "core") as db:
        db.audit("eod.finished", "eod", str(day), next=str(db.today))
        db.emit("core.day_closed", str(day), next=str(db.today))
        return {"resumed": False, "closed": day, "business_date": db.today, "steps": [{"step": s["step"], "status": s["status"]} for s in steps]}

"""Client of the posting engine (core.post_journal). The only way any service moves money."""
from decimal import Decimal

from psycopg.types.json import Json

from .db import Db
from .errors import DomainError
from .money import rnd

_internal: dict[tuple[str, str, str], int] = {}


def gl(db: Db, code: str, currency: str) -> int:
    """Internal ledger account for a GL code and currency."""
    key = (db.conn.info.dbname, code, currency)
    if key not in _internal:
        found = db.val("SELECT id FROM core.accounts WHERE kind='INTERNAL' AND gl_code=%s AND currency=%s", (code, currency))
        if found is None:
            raise DomainError("ACCOUNT_NOT_FOUND", gl=code, currency=currency)
        _internal[key] = found
    return _internal[key]


def dr(account_id: int, amount, currency: str) -> dict:
    return {"account_id": account_id, "side": "D", "amount": str(amount), "currency": currency}


def cr(account_id: int, amount, currency: str) -> dict:
    return {"account_id": account_id, "side": "C", "amount": str(amount), "currency": currency}


def post(db: Db, kind: str, description: str, entries: list[dict], key: str, *, value_date=None, reference=None, force=False) -> dict:
    payload = {"idempotency_key": key, "kind": kind, "description": description[:280], "source_service": db.service,
               "created_by": db.user_id, "entries": entries}
    if value_date:
        payload["value_date"] = value_date
    if reference:
        payload["reference"] = reference
    if force:
        payload["force"] = True
    return db.one("SELECT * FROM core.post_journal(%s::jsonb)", (Json(payload),))


def reverse(db: Db, journal_id: int, reason: str) -> dict:
    return db.one("SELECT * FROM core.reverse_journal(%s, %s, %s, %s)", (journal_id, reason[:280], db.user_id, db.service))


def balance(db: Db, account_id: int) -> dict:
    return db.need("SELECT balance, held, available FROM core.account_balances WHERE account_id=%s", (account_id,))


def mid(db: Db, currency: str, on=None) -> Decimal:
    rate = db.val("SELECT fx.mid(%s, %s)", (currency, on or db.today))
    if rate is None:
        raise DomainError("RATE_UNAVAILABLE", currency=currency)
    return rate


def to_pln(db: Db, amount, currency: str) -> Decimal:
    return rnd(Decimal(amount) * mid(db, currency))


def leg(db: Db, side: str, code: str, amount, currency: str) -> list[dict]:
    """GL side of a posting. Income and expense exist only in PLN, so a foreign-currency amount is exchanged through the FX position."""
    make = dr if side == "D" else cr
    if currency == "PLN" or code[0] not in "45":
        return [make(gl(db, code, currency), amount, currency)]
    pln = to_pln(db, amount, currency)
    out = [make(gl(db, "1610", currency), amount, currency)]
    if pln:
        contra = cr if side == "D" else dr
        out += [contra(gl(db, "1610", "PLN"), pln, "PLN"), make(gl(db, code, "PLN"), pln, "PLN")]
    return out


def fx_entries(db: Db, sell_account: int, sell_ccy: str, sell_amount, buy_account: int, buy_ccy: str, buy_amount) -> list[dict]:
    """Four-legged currency exchange through the FX position, balanced separately in each currency."""
    return [dr(sell_account, sell_amount, sell_ccy), cr(gl(db, "1610", sell_ccy), sell_amount, sell_ccy),
            dr(gl(db, "1610", buy_ccy), buy_amount, buy_ccy), cr(buy_account, buy_amount, buy_ccy)]


def accrue(db: Db, scope: str, gl_debit: str, gl_credit: str, currency: str, amount: Decimal, description: str, key: str):
    """Accumulate an unrounded accrual and post the whole-grosz difference, so rounding never drifts."""
    if not amount:
        return None
    state = db.one("""INSERT INTO core.gl_accrual_state AS s (scope, gl_debit, gl_credit, currency, accrued) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (scope, gl_debit, gl_credit, currency) DO UPDATE SET accrued = s.accrued + EXCLUDED.accrued RETURNING accrued, posted""",
                   (scope, gl_debit, gl_credit, currency, amount))
    diff = rnd(state["accrued"], currency) - state["posted"]
    if not diff:
        return None
    d, c = (gl_debit, gl_credit) if diff > 0 else (gl_credit, gl_debit)
    j = post(db, "ACCRUAL", description, leg(db, "D", d, abs(diff), currency) + leg(db, "C", c, abs(diff), currency), key)
    db.exec("UPDATE core.gl_accrual_state SET posted = posted + %s WHERE scope=%s AND gl_debit=%s AND gl_credit=%s AND currency=%s",
            (diff, scope, gl_debit, gl_credit, currency))
    return j

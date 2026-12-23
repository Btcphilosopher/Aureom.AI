"""Exchange rates, customer quotes, spot conversion and forwards."""
from datetime import timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from ...shared import ledger
from ...shared.calendar import is_business_day
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.ledger import cr, dr, gl, mid, post
from ...shared.money import quantum, rnd
from .marketdata import provider

QUOTE_SECONDS = 60


def load_rates(db: Db, on) -> dict:
    previous = {r["currency"]: r["mid"] for r in db.all("SELECT DISTINCT ON (currency) currency, mid FROM fx.rates WHERE rate_date < %s ORDER BY currency, rate_date DESC", (on,))}
    p = provider()
    rates = p.rates(on, previous)
    db.many("INSERT INTO fx.rates(currency, rate_date, mid, source) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", [(c, on, v, p.source) for c, v in rates.items()])
    return {"currencies": len(rates), "source": p.source}


def _spread(db: Db, currency: str, side: str) -> Decimal:
    return Decimal(0) if currency == "PLN" else db.need(f"SELECT {side}_spread AS s FROM fx.margins WHERE currency=%s", (currency,))["s"]


def cross(db: Db, sell: str, buy: str, side: str = "customer") -> Decimal:
    """Units of `buy` the client receives for one unit of `sell`, after the bank's spread."""
    if sell == buy:
        return Decimal(1)
    bid = mid(db, sell) * (1 - _spread(db, sell, side))   # the bank buys the currency being sold
    ask = mid(db, buy) * (1 + _spread(db, buy, side))     # and sells the currency being bought
    return bid / ask


def convert(db: Db, sell: str, buy: str, *, sell_amount=None, buy_amount=None, side="customer") -> dict:
    """Rounding always favours the published rate: the client never gets a better rate than quoted."""
    r = cross(db, sell, buy, side)
    if sell_amount is not None:
        buy_amount = (Decimal(sell_amount) * r).quantize(quantum(buy), ROUND_DOWN)
    else:
        sell_amount = (Decimal(buy_amount) / r).quantize(quantum(sell), ROUND_UP)
    if sell_amount <= 0 or buy_amount <= 0:
        raise DomainError("INVALID_AMOUNT")
    return {"sell_amount": Decimal(sell_amount), "buy_amount": Decimal(buy_amount), "rate": r.quantize(Decimal("0.00000001")),
            "margin_pln": rnd(Decimal(sell_amount) * mid(db, sell) - Decimal(buy_amount) * mid(db, buy))}


def quote(db: Db, sell: str, buy: str, sell_amount=None, buy_amount=None) -> dict:
    if sell == buy:
        raise DomainError("VALIDATION", field="buy_currency")
    for amount, ccy in ((sell_amount, sell), (buy_amount, buy)):
        if amount is not None and amount != rnd(amount, ccy):
            raise DomainError("INVALID_AMOUNT", currency=ccy)
    c = convert(db, sell, buy, sell_amount=sell_amount, buy_amount=buy_amount)
    q = db.one("""INSERT INTO fx.quotes(user_id, sell_currency, buy_currency, sell_amount, buy_amount, rate, expires_at)
        VALUES (%s,%s,%s,%s,%s,%s, now() + make_interval(secs => %s)) RETURNING *""", (db.user_id, sell, buy, c["sell_amount"], c["buy_amount"], c["rate"], QUOTE_SECONDS))
    return {**q, "margin_pln": c["margin_pln"]}


def execute_quote(db: Db, quote_id, sell_account_id: int, buy_account_id: int, customer_id: int | None = None) -> dict:
    q = db.need("SELECT *, expires_at < now() AS expired FROM fx.quotes WHERE id=%s AND user_id=%s FOR UPDATE", (quote_id, db.user_id))
    if q["used_at"]:
        done = db.one("SELECT * FROM fx.deals WHERE reference=%s", (f"FX{str(quote_id)[:8].upper()}",))
        if done:
            return done
    if q["expired"] or q["used_at"]:
        raise DomainError("QUOTE_EXPIRED")
    accounts = {r["id"]: r for r in db.all("""SELECT a.id, a.customer_id, a.currency FROM core.accounts a WHERE a.id IN (%s,%s) AND a.kind='CUSTOMER'""", (sell_account_id, buy_account_id))}
    s, b = accounts.get(sell_account_id), accounts.get(buy_account_id)
    if not s or not b or s["customer_id"] != b["customer_id"] or (customer_id and s["customer_id"] != customer_id):
        raise DomainError("ACCOUNT_NOT_FOUND")
    if s["currency"] != q["sell_currency"] or b["currency"] != q["buy_currency"]:
        raise DomainError("CURRENCY_MISMATCH")
    ref = f"FX{str(quote_id)[:8].upper()}"
    j = post(db, "FX_SPOT", f"Wymiana {q['sell_currency']}/{q['buy_currency']} @ {q['rate']:.4f}",
             ledger.fx_entries(db, sell_account_id, q["sell_currency"], q["sell_amount"], buy_account_id, q["buy_currency"], q["buy_amount"]), f"fx:{quote_id}", reference=ref)
    db.exec("UPDATE fx.quotes SET used_at=now() WHERE id=%s", (quote_id,))
    margin = rnd(q["sell_amount"] * mid(db, q["sell_currency"]) - q["buy_amount"] * mid(db, q["buy_currency"]))
    d = db.insert("fx.deals", reference=ref, kind="SPOT", customer_id=s["customer_id"], sell_account_id=sell_account_id, buy_account_id=buy_account_id,
                  sell_currency=q["sell_currency"], buy_currency=q["buy_currency"], sell_amount=q["sell_amount"], buy_amount=q["buy_amount"], rate=q["rate"], margin_pln=margin,
                  trade_date=db.today, value_date=db.today, status="SETTLED", journal_id=j["id"], created_by=db.user_id)
    db.audit("fx.spot", "fx_deal", d["id"], sell=q["sell_currency"], buy=q["buy_currency"], amount=q["sell_amount"], rate=q["rate"])
    return d


def interbank_deal(db: Db, sell: str, buy: str, buy_amount: Decimal, key: str) -> dict:
    """Spot deal of the bank itself, at treasury rates, to square or open a position. Settles through the nostro accounts."""
    c = convert(db, sell, buy, buy_amount=buy_amount, side="treasury")
    ref = f"IB{db.today:%y%m%d}{db.val('SELECT COALESCE(max(id),0)+1 FROM fx.deals'):07d}"
    done = db.one("SELECT d.* FROM fx.deals d JOIN core.journals j ON j.id=d.journal_id WHERE j.idempotency_key=%s", (key,))
    if done:
        return done

    def nostro(ccy):
        return gl(db, "1020" if ccy == "PLN" else "1110", ccy)
    j = post(db, "FX_INTERBANK", f"Transakcja międzybankowa {sell}/{buy}",
             [cr(nostro(sell), c["sell_amount"], sell), dr(gl(db, "1610", sell), c["sell_amount"], sell), dr(nostro(buy), c["buy_amount"], buy), cr(gl(db, "1610", buy), c["buy_amount"], buy)], key, reference=ref)
    d = db.insert("fx.deals", reference=ref, kind="SPOT", sell_currency=sell, buy_currency=buy, sell_amount=c["sell_amount"], buy_amount=c["buy_amount"], rate=c["rate"], margin_pln=-c["margin_pln"],
                  trade_date=db.today, value_date=db.today, status="SETTLED", journal_id=j["id"], created_by=db.user_id)
    db.audit("fx.interbank", "fx_deal", d["id"], sell=sell, buy=buy, amount=c["buy_amount"], rate=c["rate"])
    return d


def forward_rate(db: Db, sell: str, buy: str, value_date) -> Decimal:
    """Covered interest parity on the spot customer rate."""
    t = Decimal((value_date - db.today).days) / 365

    def r(ccy):
        return db.val("SELECT rate FROM lending.index_rates WHERE code='POLSTR' ORDER BY rate_date DESC LIMIT 1") or Decimal("0.04") if ccy == "PLN" \
            else db.val("SELECT interest_rate FROM fx.margins WHERE currency=%s", (ccy,))
    return cross(db, sell, buy) * (1 + r(buy) * t) / (1 + r(sell) * t)


def book_forward(db: Db, sell_account_id: int, buy_account_id: int, sell_amount: Decimal, value_date) -> dict:
    s = db.need("SELECT id, currency, customer_id FROM core.accounts WHERE id=%s AND kind='CUSTOMER'", (sell_account_id,))
    b = db.need("SELECT id, currency, customer_id FROM core.accounts WHERE id=%s AND kind='CUSTOMER'", (buy_account_id,))
    if s["customer_id"] != b["customer_id"] or s["currency"] == b["currency"]:
        raise DomainError("CURRENCY_MISMATCH")
    if value_date <= db.today + timedelta(days=2) or value_date > db.today + timedelta(days=730) or not is_business_day(value_date):
        raise DomainError("VALIDATION", field="value_date")
    rate = forward_rate(db, s["currency"], b["currency"], value_date)
    buy_amount = (sell_amount * rate).quantize(quantum(b["currency"]), ROUND_DOWN)
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM fx.deals")
    d = db.insert("fx.deals", reference=f"FWD{n:07d}", kind="FORWARD", customer_id=s["customer_id"], sell_account_id=s["id"], buy_account_id=b["id"], sell_currency=s["currency"],
                  buy_currency=b["currency"], sell_amount=sell_amount, buy_amount=buy_amount, rate=rate.quantize(Decimal("0.00000001")),
                  margin_pln=rnd(sell_amount * mid(db, s["currency"]) - buy_amount * mid(db, b["currency"])), trade_date=db.today, value_date=value_date, status="OPEN", created_by=db.user_id)
    db.audit("fx.forward", "fx_deal", d["id"], value_date=value_date, rate=rate)
    return d


def settle_forwards(db: Db) -> dict:
    settled = failed = 0
    for d in db.all("SELECT * FROM fx.deals WHERE status='OPEN' AND value_date <= %s ORDER BY id FOR UPDATE", (db.today,)):
        try:
            with db.conn.transaction():
                j = post(db, "FX_FORWARD", f"Rozliczenie terminowe {d['reference']}",
                         ledger.fx_entries(db, d["sell_account_id"], d["sell_currency"], d["sell_amount"], d["buy_account_id"], d["buy_currency"], d["buy_amount"]), f"fwd:{d['id']}", reference=d["reference"])
                db.exec("UPDATE fx.deals SET status='SETTLED', journal_id=%s WHERE id=%s", (j["id"], d["id"]))
            settled += 1
        except Exception as exc:
            from ...shared.errors import from_database
            if from_database(exc) is None:
                raise
            db.exec("UPDATE fx.deals SET status='FAILED' WHERE id=%s", (d["id"],))
            db.audit("fx.forward_failed", "fx_deal", d["id"], reason=from_database(exc).code)
            failed += 1
    return {"settled": settled, "failed": failed}


def positions(db: Db) -> list[dict]:
    """Net open position per currency: every on-balance-sheet item plus unsettled forwards."""
    return db.all("""WITH bal AS (
          SELECT a.currency, sum(CASE WHEN a.gl_code <> '1610' THEN b.debit_total - b.credit_total ELSE 0 END) AS net
          FROM core.accounts a JOIN core.balances b ON b.account_id=a.id JOIN core.gl_accounts g ON g.code=a.gl_code WHERE a.currency<>'PLN' AND g.type<>'OFF_BALANCE' GROUP BY 1),
        fwd AS (SELECT currency, sum(amount) AS net FROM (SELECT sell_currency AS currency, sell_amount AS amount FROM fx.deals WHERE status='OPEN'
          UNION ALL SELECT buy_currency, -buy_amount FROM fx.deals WHERE status='OPEN') x WHERE currency<>'PLN' GROUP BY 1)
        SELECT c.code AS currency, COALESCE(bal.net,0) AS spot, COALESCE(fwd.net,0) AS forward, COALESCE(bal.net,0)+COALESCE(fwd.net,0) AS net,
               fx.mid(c.code, core.business_date()) AS mid, round((COALESCE(bal.net,0)+COALESCE(fwd.net,0)) * fx.mid(c.code, core.business_date()), 2) AS net_pln
        FROM core.currencies c LEFT JOIN bal ON bal.currency=c.code LEFT JOIN fwd ON fwd.currency=c.code WHERE c.code<>'PLN' ORDER BY abs(COALESCE(bal.net,0)+COALESCE(fwd.net,0)) * fx.mid(c.code, core.business_date()) DESC""")


def revalue(db: Db) -> dict:
    """Bring the PLN counter-value of the FX position to the day's mid rates; the difference is the FX result."""
    acc = gl(db, "1610", "PLN")
    foreign = db.val("""SELECT COALESCE(sum((b.debit_total-b.credit_total) * fx.mid(a.currency, %s)),0) FROM core.accounts a JOIN core.balances b ON b.account_id=a.id
        WHERE a.gl_code='1610' AND a.currency<>'PLN'""", (db.today,))
    pln = db.val("SELECT COALESCE(sum(debit_total-credit_total),0) FROM core.balances WHERE account_id=%s", (acc,))
    result = -rnd(foreign + pln)  # credit left on the position = value gained but not yet recognised
    if result:
        income = gl(db, "4210", "PLN")
        debit, credit = (acc, income) if result > 0 else (income, acc)
        post(db, "FX_REVALUATION", f"Rewaluacja pozycji walutowej {db.today}", [dr(debit, abs(result), "PLN"), cr(credit, abs(result), "PLN")], f"reval:{db.today}")
    return {"result_pln": result}

"""Payment life cycle.

    create ─► HELD (sanctions) ─► PENDING_APPROVAL ─► SCHEDULED ─► ACCEPTED ─► SENT ─► SETTLED
                    └► REJECTED         └► REJECTED      └► CANCELLED      └► FAILED        └► RETURNED

ACCEPTED means the customer has been debited and the money sits in "payments in transit" (GL 2210). SETTLED moves it from
there to the bank's account at NBP (GL 1020) or a correspondent (GL 1110). FAILED and RETURNED are compensating journals.
"""
import csv
import hashlib
import io
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from psycopg.types.json import Json

from ...shared import approvals, ledger
from ...shared.calendar import add_months
from ...shared.config import settings
from ...shared.db import Db
from ...shared.errors import DomainError, from_database
from ...shared.ledger import cr, dr, gl, leg, post
from ...shared.money import rnd
from ...shared.validators import SEPA_COUNTRIES, is_own_iban, normalise_iban, validate_bic
from ..compliance import service as compliance
from ..fx import service as fx
from . import rails

FINAL = {"SETTLED", "REJECTED", "FAILED", "RETURNED", "CANCELLED"}


def nostro(db: Db, currency: str) -> int:
    return gl(db, "1020" if currency == "PLN" else "1110", currency)


def find_bank(db: Db, iban: str, bic: str | None) -> dict | None:
    if iban.startswith("PL"):
        return db.one("SELECT * FROM payments.banks WHERE sort_prefix = left(%s, length(sort_prefix)) ORDER BY length(sort_prefix) DESC LIMIT 1", (iban[4:12],))
    return db.one("SELECT * FROM payments.banks WHERE bic=%s", (bic,)) if bic else None


def choose_rail(iban: str, currency: str, instant: bool, amount: Decimal) -> str:
    if is_own_iban(iban):
        return "INTERNAL"
    if currency == "PLN" and iban.startswith("PL"):
        return "EXPRESS_ELIXIR" if instant else ("ELIXIR" if amount <= rails.Elixir.maximum else "SORBNET")
    if currency == "EUR" and iban[:2] in SEPA_COUNTRIES:
        return "TARGET" if instant else "SEPA"
    return "SWIFT"


def fee_pln(rail: str, amount_pln: Decimal, business: bool) -> Decimal:
    return {"INTERNAL": Decimal(0), "ELIXIR": Decimal("1.00") if business else Decimal(0), "EXPRESS_ELIXIR": Decimal("5.00"), "BLIK": Decimal(0),
            "SEPA": Decimal("5.00"), "TARGET": Decimal("40.00"), "SORBNET": Decimal("35.00"), "SWIFT": min(max(rnd(amount_pln * Decimal("0.003")), Decimal(30)), Decimal(200))}[rail]


def move(db: Db, p: dict, status: str, detail: str | None = None, **cols) -> dict:
    if status in FINAL:
        cols["completed_at"] = db.val("SELECT now()")
    if status in ("REJECTED", "FAILED") and not p.get("booked_on"):
        cols["booked_on"] = db.today
    sets = "".join(f", {k}=%s" for k in cols)
    updated = db.one(f"UPDATE payments.payments SET status=%s{sets} WHERE id=%s RETURNING *", (status, *[Json(v) if isinstance(v, dict) else v for v in cols.values()], p["id"]))
    db.insert("payments.events", payment_id=p["id"], from_status=p["status"], to_status=status, detail=detail, user_id=db.user_id)
    db.emit("payment." + status.lower(), p["id"], reference=p["reference"], rail=p["rail"], amount=p["amount"], currency=p["currency"])
    return updated


# ── creation ──
def create(db: Db, *, debtor_account_id: int, creditor_name: str, creditor_iban: str, amount: Decimal, currency: str = "PLN", title: str, key: str, creditor_bic=None,
           creditor_country=None, kind="TRANSFER", rail=None, instant=False, execute_on=None, charge_bearer="SHA", extra=None, customer_id=None,
           batch_id=None, standing_order_id=None, mandate_id=None, soft=False) -> dict:
    """Create and advance a payment. With `soft`, refusals are recorded as REJECTED instead of raised (scheduled and bulk payments)."""
    seen = db.one("SELECT * FROM payments.payments WHERE idempotency_key=%s", (key,))
    if seen:
        if (seen["debtor_account_id"], seen["amount"], seen["currency"], seen["creditor_iban"]) != (debtor_account_id, amount, currency, _norm(creditor_iban, creditor_country)):
            raise DomainError("IDEMPOTENCY_CONFLICT")
        return seen
    a = db.need("""SELECT a.*, c.display_name AS holder, c.kind AS customer_kind FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id
        WHERE a.id=%s AND a.kind='CUSTOMER'""", (debtor_account_id,))
    if customer_id and not db.val("SELECT 1 FROM core.account_holders WHERE account_id=%s AND customer_id=%s", (debtor_account_id, customer_id)):
        raise DomainError("ACCOUNT_NOT_FOUND")
    if a["matures_on"]:
        raise DomainError("ACCOUNT_BLOCKED", account=a["number"])
    compliance.require_verified(db, a["customer_id"])
    if amount <= 0 or amount != rnd(amount, currency):
        raise DomainError("INVALID_AMOUNT", currency=currency)
    iban = _norm(creditor_iban, creditor_country)
    country = iban[:2] if iban[:2].isalpha() else creditor_country
    if db.val("SELECT 1 FROM compliance.country_risk WHERE country=%s AND level='PROHIBITED'", (country,)):
        raise DomainError("COUNTRY_PROHIBITED", country=country)
    rail = rail or choose_rail(iban, currency, instant, amount)
    creditor = None
    if rail == "INTERNAL" or (rail == "BLIK" and is_own_iban(iban)):
        creditor = db.need("SELECT id, currency, status, matures_on FROM core.accounts WHERE number=%s AND kind='CUSTOMER'", (iban,))
        if creditor["id"] == debtor_account_id:
            raise DomainError("SAME_ACCOUNT")
        if creditor["currency"] != currency:
            raise DomainError("CURRENCY_MISMATCH", account_currency=creditor["currency"])
        if creditor["matures_on"]:
            raise DomainError("ACCOUNT_BLOCKED", account=iban)
    bank = find_bank(db, iban, creditor_bic)
    data = {"kind": kind, "rail": rail, "debtor_account_id": debtor_account_id, "creditor_account_id": creditor["id"] if creditor else None, "debtor_name": a["holder"],
            "debtor_iban": a["number"], "creditor_name": creditor_name.strip(), "creditor_iban": iban, "creditor_bic": validate_bic(creditor_bic) if creditor_bic else (bank or {}).get("bic"),
            "creditor_country": country, "amount": amount, "currency": currency, "title": title.strip(), "execute_on": max(execute_on or db.today, db.today), "charge_bearer": charge_bearer}
    if rail != "INTERNAL":
        rails.get(rail).validate(data, bank)
    base_pln = ledger.to_pln(db, amount, currency)
    fee = rnd(fee_pln(rail, base_pln, a["customer_kind"] == "COMPANY") / ledger.mid(db, a["currency"]), a["currency"])
    ref = f"P{db.today:%y%m%d}{db.val('SELECT nextval(%s)', ('payments.reference_seq',)):08d}"
    p = db.insert("payments.payments", reference=ref, direction="INTERNAL" if creditor else "OUT", status="SCHEDULED", fee=fee, extra=extra or {}, batch_id=batch_id,
                  standing_order_id=standing_order_id, mandate_id=mandate_id, idempotency_key=key, created_by=db.user_id, debit_currency=a["currency"], **data)
    db.insert("payments.events", payment_id=p["id"], to_status="SCHEDULED", detail="created", user_id=db.user_id)
    db.audit("payment.created", "payment", p["id"], reference=ref, rail=rail, amount=amount, currency=currency)
    return advance(db, p, soft=soft)


def _norm(iban: str, country: str | None) -> str:
    raw = (iban or "").replace(" ", "").replace("-", "").upper()
    if country and country not in ("PL",) and not raw[:2].isalpha():  # countries without IBAN (US, CA, AU, JP …)
        if not 4 <= len(raw) <= 34 or not raw.isalnum():
            raise DomainError("INVALID_IBAN", value=iban)
        return raw
    return normalise_iban(raw)


def advance(db: Db, p: dict, soft=False) -> dict:
    """Take a payment through screening, approvals and its date, as far as it can go now."""
    done = dict(p["extra"])
    if "screened" not in done:
        s = compliance.screen(db, p["creditor_name"], payment_id=p["id"]) if p["direction"] != "INTERNAL" else {"match": None}
        done["screened"] = True
        db.exec("UPDATE payments.payments SET extra=%s WHERE id=%s", (Json(done), p["id"]))
        p = {**p, "extra": done}
        if s["match"]:
            return move(db, p, "HELD", "sanctions screening")
    amount_pln = ledger.to_pln(db, p["amount"], p["currency"])
    owner = db.val("SELECT customer_id FROM core.accounts WHERE id=%s", (p["debtor_account_id"],))
    title = f"{p['reference']} · {p['creditor_name']} · {p['amount']} {p['currency']}"
    if "customer_approved" not in done and p["batch_id"] is None and p["kind"] in ("TRANSFER", "TAX", "SOCIAL_INSURANCE"):
        n = db.val("SELECT approvals FROM payments.approval_policies WHERE customer_id=%s AND from_amount_pln <= %s ORDER BY from_amount_pln DESC LIMIT 1", (owner, amount_pln))
        if n:
            approvals.request(db, "payments.customer", "payment", p["id"], title, "portal.approve", amount_pln=amount_pln, required=n, scope="CUSTOMER", customer_id=owner)
            return move(db, p, "PENDING_APPROVAL", "company signatories")
    if "bank_approved" not in done and amount_pln >= settings().bank_approval_threshold_pln:
        approvals.request(db, "payments.bank", "payment", p["id"], title, "payments.approve", amount_pln=amount_pln, required=approvals.tiers(amount_pln, (0, 1), (10_000_000, 2)))
        return move(db, p, "PENDING_APPROVAL", "bank control")
    if p["execute_on"] > db.today:
        return p if p["status"] == "SCHEDULED" else move(db, p, "SCHEDULED")
    return execute(db, p, soft)


def _continue(flag: str):
    def run(db: Db, req: dict):
        p = db.need("SELECT * FROM payments.payments WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
        if p["status"] != "PENDING_APPROVAL":
            raise DomainError("INVALID_STATE", status=p["status"])
        extra = {**p["extra"], flag: True}
        db.exec("UPDATE payments.payments SET extra=%s WHERE id=%s", (Json(extra), p["id"]))
        r = advance(db, {**p, "extra": extra}, soft=True)
        return {"id": r["id"], "status": r["status"], "failure_code": r["failure_code"]}
    return run


def _refuse(db: Db, req: dict, comment):
    p = db.need("SELECT * FROM payments.payments WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    move(db, p, "REJECTED", comment, failure_code="APPROVAL_REFUSED")


approvals.operation("payments.customer", on_reject=_refuse)(_continue("customer_approved"))
approvals.operation("payments.bank", on_reject=_refuse)(_continue("bank_approved"))


def release_hold(db: Db, payment_id: int, allow: bool):
    p = db.need("SELECT * FROM payments.payments WHERE id=%s FOR UPDATE", (payment_id,))
    if p["status"] != "HELD":
        return p
    return advance(db, p, soft=True) if allow else move(db, p, "REJECTED", "sanctions", failure_code="SANCTIONS")


# ── execution ──
def execute(db: Db, p: dict, soft=False) -> dict:
    try:
        with db.conn.transaction():  # savepoint
            return _execute(db, p)
    except DomainError as err:
        error = err
    except Exception as exc:
        error = from_database(exc)
        if error is None or error.code == "RETRY":
            raise
    if not soft:
        raise error
    return move(db, p, "REJECTED", error.message("en"), failure_code=error.code)


def _execute(db: Db, p: dict) -> dict:
    a = db.need("SELECT id, currency, customer_id FROM core.accounts WHERE id=%s", (p["debtor_account_id"],))
    transit = gl(db, "2210", p["currency"])
    target = p["creditor_account_id"] or transit
    rate = None
    if a["currency"] == p["currency"]:
        debit = p["amount"]
        entries = [dr(a["id"], debit, a["currency"]), cr(target, p["amount"], p["currency"])]
    else:
        c = fx.convert(db, a["currency"], p["currency"], buy_amount=p["amount"])
        debit, rate = c["sell_amount"], c["rate"]
        entries = ledger.fx_entries(db, a["id"], a["currency"], debit, target, p["currency"], p["amount"])
    if p["fee"]:
        entries += [dr(a["id"], p["fee"], a["currency"]), *leg(db, "C", "4110", p["fee"], a["currency"])]
    j = post(db, "PAYMENT", f"{p['title']} · {p['creditor_name']}", entries, f"pay:{p['id']}", reference=p["reference"])
    cols = {"journal_id": j["id"], "debit_amount": debit, "fx_rate": rate, "accepted_at": db.val("SELECT now()"), "booked_on": db.today}
    p = move(db, p, "ACCEPTED", j["txn_id"], **cols)
    compliance.monitor_payment(db, p, a["customer_id"])
    if p["creditor_account_id"]:
        return move(db, p, "SETTLED", "internal")
    if rails.get(p["rail"]).instant:
        return settle(db, send(db, p))
    return p


def send(db: Db, p: dict) -> dict:
    rail = rails.get(p["rail"])
    fmt, body = rail.build(p)
    db.insert("payments.messages", payment_id=p["id"], rail=p["rail"], format=fmt, direction="OUT", body=body)
    ack = rail.submit(p, body)
    if not ack.accepted:
        ledger.reverse(db, p["journal_id"], f"Płatność odrzucona przez {p['rail']}: {ack.code}")
        return move(db, p, "FAILED", ack.code, failure_code=ack.code, rail_reference=ack.reference)
    return move(db, p, "SENT", ack.reference, rail_reference=ack.reference)


def settle(db: Db, p: dict) -> dict:
    if p["status"] != "SENT":
        return p
    j = post(db, "SETTLEMENT", f"Rozrachunek {p['rail']} {p['reference']}", [dr(gl(db, "2210", p["currency"]), p["amount"], p["currency"]), cr(nostro(db, p["currency"]), p["amount"], p["currency"])],
             f"settle:{p['id']}", reference=p["rail_reference"])
    return move(db, p, "SETTLED", j["txn_id"], settlement_journal_id=j["id"])


def run_session(db: Db, rail: str) -> dict:
    """One clearing session: send everything accepted and settle what the rail took."""
    out = {"rail": rail, "sent": 0, "settled": 0, "failed": 0}
    for p in db.all("SELECT * FROM payments.payments WHERE rail=%s AND status IN ('ACCEPTED','SENT') AND direction='OUT' ORDER BY id FOR UPDATE SKIP LOCKED", (rail,)):
        p = send(db, p) if p["status"] == "ACCEPTED" else p
        out["sent"] += 1
        p = settle(db, p)
        out["settled" if p["status"] == "SETTLED" else "failed"] += 1
    db.audit("rail.session", "rail", rail, **out)
    return out


def return_payment(db: Db, payment_id: int, code: str) -> dict:
    """The beneficiary's bank sends a settled payment back (R-transaction)."""
    p = db.need("SELECT * FROM payments.payments WHERE id=%s FOR UPDATE", (payment_id,))
    if p["status"] != "SETTLED" or p["direction"] != "OUT":
        raise DomainError("INVALID_STATE", status=p["status"])
    j = post(db, "PAYMENT_RETURN", f"Zwrot płatności {p['reference']} ({code})", [dr(nostro(db, p["currency"]), p["amount"], p["currency"]), cr(gl(db, "2210", p["currency"]), p["amount"], p["currency"])],
             f"return:{p['id']}", reference=p["reference"])
    a = db.need("SELECT id, currency FROM core.accounts WHERE id=%s", (p["debtor_account_id"],))
    if a["currency"] == p["currency"]:
        entries = [dr(gl(db, "2210", p["currency"]), p["amount"], p["currency"]), cr(a["id"], p["amount"], p["currency"])]
    else:
        c = fx.convert(db, p["currency"], a["currency"], sell_amount=p["amount"])
        entries = ledger.fx_entries(db, gl(db, "2210", p["currency"]), p["currency"], p["amount"], a["id"], a["currency"], c["buy_amount"])
    post(db, "PAYMENT_RETURN", f"Zwrot płatności {p['reference']} ({code})", entries, f"return-credit:{p['id']}", reference=p["reference"], force=True)
    db.audit("payment.returned", "payment", p["id"], code=code, journal=j["txn_id"])
    return move(db, p, "RETURNED", code, failure_code=code)


def cancel(db: Db, payment_id: int, customer_id=None) -> dict:
    p = db.need("SELECT p.* FROM payments.payments p JOIN core.accounts a ON a.id=p.debtor_account_id WHERE p.id=%s AND (%s::bigint IS NULL OR a.customer_id=%s) FOR UPDATE OF p", (payment_id, customer_id, customer_id))
    if p["status"] not in ("SCHEDULED", "PENDING_APPROVAL"):
        raise DomainError("INVALID_STATE", status=p["status"])
    db.exec("UPDATE iam.approval_requests SET status='CANCELLED', decided_at=now() WHERE entity_type='payment' AND entity_id=%s AND status='PENDING'", (str(p["id"]),))
    db.audit("payment.cancelled", "payment", p["id"])
    return move(db, p, "CANCELLED")


def receive(db: Db, *, creditor_iban: str, debtor_name: str, debtor_iban: str | None, amount: Decimal, currency: str, title: str, rail: str, key: str) -> dict:
    """Incoming payment from a rail. Unknown, closed or blocked accounts go to 'unallocated receipts' for investigation."""
    seen = db.one("SELECT * FROM payments.payments WHERE idempotency_key=%s", (key,))
    if seen:
        return seen
    iban = normalise_iban(creditor_iban)
    a = db.one("""SELECT a.id, a.customer_id, a.currency, a.status, a.block_credit, c.display_name FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id
        WHERE a.number=%s AND a.kind='CUSTOMER' AND a.matures_on IS NULL""", (iban,))
    ok = a and a["status"] != "CLOSED" and not a["block_credit"]
    if ok and a["currency"] != currency:
        credit = fx.convert(db, currency, a["currency"], sell_amount=amount)
        entries = ledger.fx_entries(db, nostro(db, currency), currency, amount, a["id"], a["currency"], credit["buy_amount"])
    else:
        entries = [dr(nostro(db, currency), amount, currency), cr(a["id"] if ok else gl(db, "2220", currency), amount, currency)]
    ref = f"P{db.today:%y%m%d}{db.val('SELECT nextval(%s)', ('payments.reference_seq',)):08d}"
    j = post(db, "PAYMENT_IN", f"{title} · {debtor_name}", entries, "in:" + key, reference=ref)
    p = db.insert("payments.payments", reference=ref, direction="IN", kind="TRANSFER", rail=rail, status="SETTLED", creditor_account_id=a["id"] if ok else None, debtor_name=debtor_name,
                  debtor_iban=debtor_iban, creditor_name=a["display_name"] if a else "?", creditor_iban=iban, creditor_country="PL", amount=amount, currency=currency, title=title[:140], execute_on=db.today,
                  booked_on=db.today, journal_id=j["id"], idempotency_key=key, created_by=db.user_id, accepted_at=db.val("SELECT now()"), completed_at=db.val("SELECT now()"),
                  failure_code=None if ok else "UNALLOCATED")
    db.insert("payments.events", payment_id=p["id"], to_status="SETTLED", detail=j["txn_id"], user_id=db.user_id)
    compliance.screen(db, debtor_name, payment_id=p["id"])
    if ok:
        compliance.monitor_payment(db, p, a["customer_id"])
    return p


# ── scheduled work (end of day / worker) ──
def run_scheduled(db: Db) -> dict:
    out = {"executed": 0, "rejected": 0}
    for p in db.all("SELECT * FROM payments.payments WHERE status='SCHEDULED' AND execute_on <= %s ORDER BY id FOR UPDATE SKIP LOCKED", (db.today,)):
        out["rejected" if advance(db, p, soft=True)["status"] == "REJECTED" else "executed"] += 1
    return out


STEPS = {"WEEKLY": None, "MONTHLY": 1, "QUARTERLY": 3, "YEARLY": 12}


def next_run(order: dict, runs: int):
    if order["frequency"] == "WEEKLY":
        return order["start_on"] + timedelta(weeks=runs)
    return add_months(order["start_on"], STEPS[order["frequency"]] * runs)  # from the start date, so the 31st does not drift to the 28th


def run_standing_orders(db: Db) -> dict:
    n = 0
    for o in db.all("SELECT * FROM payments.standing_orders WHERE status='ACTIVE' AND next_run <= %s ORDER BY id FOR UPDATE", (db.today,)):
        try:
            create(db, debtor_account_id=o["account_id"], creditor_name=o["creditor_name"], creditor_iban=o["creditor_iban"], amount=o["amount"], currency=o["currency"], title=o["title"],
                   key=f"so:{o['id']}:{o['next_run']}", kind="STANDING_ORDER", standing_order_id=o["id"], soft=True)
        except DomainError as err:
            db.audit("standing_order.failed", "standing_order", o["id"], code=err.code)
        following = next_run(o, o["runs"] + 1)
        ended = o["end_on"] and following > o["end_on"]
        db.exec("UPDATE payments.standing_orders SET runs=runs+1, next_run=%s, status=%s WHERE id=%s", (following, "ENDED" if ended else "ACTIVE", o["id"]))
        n += 1
    return {"run": n}


def collect_direct_debit(db: Db, reference: str, amount: Decimal, title: str, key: str) -> dict:
    """A creditor collects under a mandate the customer has signed."""
    m = db.one("SELECT * FROM payments.mandates WHERE reference=%s AND status='ACTIVE' FOR UPDATE", (reference,))
    if not m or (m["max_amount"] and amount > m["max_amount"]):
        raise DomainError("MANDATE_INVALID", reference=reference, maximum=m["max_amount"] if m else None)
    return create(db, debtor_account_id=m["account_id"], creditor_name=m["creditor_name"], creditor_iban=m["creditor_iban"], amount=amount, title=title, key=key, kind="DIRECT_DEBIT", mandate_id=m["id"], soft=True)


# ── bulk and salary files ──
def parse_file(content: str) -> tuple[list[dict], list[dict]]:
    """name;iban;amount;title - one payment per line, Polish or English decimals. All errors are reported, not just the first."""
    rows, errors = [], []
    for n, line in enumerate(csv.reader(io.StringIO(content.strip()), delimiter=";"), 1):
        if not line or line[0].strip().lower() in ("name", "nazwa"):
            continue
        try:
            if len(line) != 4 or not line[0].strip() or not line[3].strip():
                raise DomainError("VALIDATION")
            amount = Decimal(line[2].strip().replace("\u00a0", "").replace(" ", "").replace(",", "."))
            if not amount.is_finite() or amount <= 0 or amount != rnd(amount):
                raise DomainError("INVALID_AMOUNT")
            rows.append({"line": n, "name": line[0].strip()[:140], "iban": normalise_iban(line[1]), "amount": amount, "title": line[3].strip()[:140]})
        except (DomainError, InvalidOperation) as exc:
            errors.append({"line": n, "code": exc.code if isinstance(exc, DomainError) else "INVALID_AMOUNT"})
    return rows, errors


def submit_batch(db: Db, account_id: int, kind: str, content: str, customer_id=None) -> dict:
    a = db.need("SELECT a.id, a.currency, a.customer_id, a.number, c.display_name FROM core.accounts a JOIN crm.customers c ON c.id=a.customer_id WHERE a.id=%s AND a.kind='CUSTOMER'", (account_id,))
    if customer_id and a["customer_id"] != customer_id:
        raise DomainError("ACCOUNT_NOT_FOUND")
    compliance.require_verified(db, a["customer_id"])
    rows, errors = parse_file(content)
    if errors or not rows or len(rows) > 10_000:
        raise DomainError("FILE_INVALID", errors=errors[:100])
    digest = hashlib.sha256("\n".join(f"{r['iban']};{r['amount']};{r['title']};{r['name']}" for r in rows).encode()).hexdigest()
    if db.val("SELECT 1 FROM payments.batches WHERE account_id=%s AND file_hash=%s", (account_id, digest)):
        raise DomainError("DUPLICATE_FILE")
    total = sum(r["amount"] for r in rows)
    n = db.val("SELECT COALESCE(max(id),0)+1 FROM payments.batches")
    b = db.insert("payments.batches", reference=f"B{db.today:%y%m%d}{n:05d}", kind=kind, account_id=account_id, item_count=len(rows), total_amount=total, currency=a["currency"], file_hash=digest, created_by=db.user_id)
    total_pln = ledger.to_pln(db, total, a["currency"])
    policy = db.val("SELECT approvals FROM payments.approval_policies WHERE customer_id=%s AND from_amount_pln <= %s ORDER BY from_amount_pln DESC LIMIT 1", (a["customer_id"], total_pln))
    signatories = db.val("""SELECT count(*) FROM iam.users u JOIN iam.user_roles r ON r.user_id=u.id WHERE u.customer_id=%s AND r.role_code='CUSTOMER_APPROVER' AND u.status='ACTIVE' AND u.id<>%s""", (a["customer_id"], db.user_id))
    payload = {"rows": [{**r, "amount": str(r["amount"])} for r in rows]}
    title = f"{b['reference']} · {a['display_name']} · {len(rows)} × {kind} · {total} {a['currency']}"
    if signatories:
        approvals.request(db, "payments.batch", "batch", b["id"], title, "portal.approve", amount_pln=total_pln, required=max(1, min(policy or 1, signatories)), scope="CUSTOMER", customer_id=a["customer_id"], payload=payload)
    else:
        approvals.request(db, "payments.batch", "batch", b["id"], title, "payments.approve", amount_pln=total_pln, payload=payload)
    db.audit("batch.submitted", "batch", b["id"], items=len(rows), total=total)
    return b


def _refuse_batch(db: Db, req: dict, comment):
    db.exec("UPDATE payments.batches SET status='REJECTED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("payments.batch", on_reject=_refuse_batch)
def run_batch(db: Db, req: dict) -> dict:
    b = db.need("SELECT * FROM payments.batches WHERE id=%s FOR UPDATE", (int(req["entity_id"]),))
    ok = 0
    for r in req["payload"]["rows"]:
        try:
            p = create(db, debtor_account_id=b["account_id"], creditor_name=r["name"], creditor_iban=r["iban"], amount=Decimal(r["amount"]), currency=b["currency"], title=r["title"],
                       key=f"batch:{b['id']}:{r['line']}", kind="SALARY" if b["kind"] == "SALARY" else "TRANSFER", batch_id=b["id"], soft=True)
            ok += p["status"] not in ("REJECTED", "FAILED")
        except DomainError as err:
            db.audit("batch.item_refused", "batch", b["id"], line=r["line"], code=err.code)
    status = "COMPLETED" if ok == b["item_count"] else "PARTIAL"
    db.exec("UPDATE payments.batches SET status=%s WHERE id=%s", (status, b["id"]))
    return {"status": status, "accepted": ok, "items": b["item_count"]}


# ── tax ──
def tax_account(identifier: str) -> str:
    """Individual tax micro-account (mikrorachunek podatkowy): NBP sort code 10100071, 222, 1 = PESEL / 2 = NIP, identifier."""
    from ...shared.validators import make_iban, validate_nip, validate_pesel
    kind, number = ("1", validate_pesel(identifier)) if len(identifier) == 11 else ("2", validate_nip(identifier))
    return make_iban("10100071", "222" + kind + number.ljust(12, "0"))


# ── BLIK ──
def issue_blik_code(db: Db, account_id: int, customer_id: int) -> dict:
    a = db.need("SELECT a.currency, a.status FROM core.accounts a JOIN core.account_holders h ON h.account_id=a.id WHERE a.id=%s AND h.customer_id=%s AND a.kind='CUSTOMER'", (account_id, customer_id))
    if a["currency"] != "PLN" or a["status"] != "ACTIVE":
        raise DomainError("RAIL_CURRENCY", rail="BLIK")
    compliance.require_verified(db, customer_id)
    for _ in range(20):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if not db.val("SELECT 1 FROM payments.blik_codes WHERE code=%s AND used_at IS NULL AND expires_at > now()", (code,)):
            return db.one("INSERT INTO payments.blik_codes(code, account_id, expires_at) VALUES (%s,%s, now() + interval '2 minutes') RETURNING code, expires_at", (code, account_id))
    raise DomainError("RETRY")


def redeem_blik_code(db: Db, code: str, merchant: str, merchant_iban: str, amount: Decimal, key: str) -> dict:
    c = db.one("SELECT * FROM payments.blik_codes WHERE code=%s AND used_at IS NULL AND expires_at > now() ORDER BY issued_at DESC LIMIT 1 FOR UPDATE", (code,))
    if not c:
        raise DomainError("BLIK_CODE_INVALID")
    db.exec("UPDATE payments.blik_codes SET used_at=now() WHERE code=%s AND issued_at=%s", (code, c["issued_at"]))
    return create(db, debtor_account_id=c["account_id"], creditor_name=merchant, creditor_iban=merchant_iban, amount=amount, title=f"BLIK {merchant}", key=key, kind="BLIK_CODE", rail="BLIK")


def blik_to_phone(db: Db, account_id: int, phone: str, name: str, amount: Decimal, title: str, key: str, customer_id: int) -> dict:
    iban = db.val("SELECT a.number FROM payments.blik_aliases b JOIN core.accounts a ON a.id=b.account_id WHERE phone=%s", (phone,))
    if not iban:
        raise DomainError("NOT_FOUND", phone=phone)
    return create(db, debtor_account_id=account_id, creditor_name=name, creditor_iban=iban, amount=amount, title=title, key=key, kind="BLIK_P2P", rail="BLIK", customer_id=customer_id)


# ── monitoring ──
def monitor(db: Db, days: int) -> dict:
    span = (db.today - timedelta(days=days - 1), db.today)
    return {
        "today": db.one("""SELECT count(*) FILTER (WHERE status='SETTLED') AS processed, count(*) FILTER (WHERE status IN ('PENDING_APPROVAL','HELD','SCHEDULED','ACCEPTED','SENT')) AS pending,
              count(*) FILTER (WHERE status IN ('FAILED','RETURNED')) AS failed, count(*) FILTER (WHERE status='REJECTED') AS rejected,
              COALESCE(sum(amount * fx.mid(currency, booked_on)) FILTER (WHERE status IN ('ACCEPTED','SENT','SETTLED')), 0) AS volume_pln,
              avg(extract(epoch FROM completed_at - accepted_at)) FILTER (WHERE status='SETTLED' AND direction='OUT') AS avg_seconds
            FROM payments.payments WHERE booked_on = %s OR (booked_on IS NULL AND status IN ('PENDING_APPROVAL','HELD','SCHEDULED'))""", (db.today,)),
        "daily": db.all("""SELECT booked_on AS date, count(*) FILTER (WHERE status IN ('ACCEPTED','SENT','SETTLED')) AS processed, count(*) FILTER (WHERE status IN ('FAILED','RETURNED')) AS failed,
              count(*) FILTER (WHERE status='REJECTED') AS rejected, COALESCE(sum(amount * fx.mid(currency, booked_on)) FILTER (WHERE status IN ('ACCEPTED','SENT','SETTLED')), 0) AS volume_pln
            FROM payments.payments WHERE booked_on BETWEEN %s AND %s GROUP BY 1 ORDER BY 1""", span),
        "rails": db.all("""SELECT rail, count(*) AS payments, count(*) FILTER (WHERE status='SETTLED') AS settled, count(*) FILTER (WHERE status IN ('ACCEPTED','SENT')) AS in_clearing,
              count(*) FILTER (WHERE status IN ('FAILED','RETURNED','REJECTED')) AS unsuccessful, COALESCE(sum(amount * fx.mid(currency, booked_on)) FILTER (WHERE status IN ('ACCEPTED','SENT','SETTLED')), 0) AS volume_pln,
              avg(extract(epoch FROM completed_at - accepted_at)) FILTER (WHERE status='SETTLED') AS avg_seconds
            FROM payments.payments WHERE booked_on BETWEEN %s AND %s GROUP BY 1 ORDER BY volume_pln DESC""", span),
        "failures": db.all("SELECT failure_code, count(*) AS n FROM payments.payments WHERE failure_code IS NOT NULL AND booked_on BETWEEN %s AND %s GROUP BY 1 ORDER BY 2 DESC", span),
    }

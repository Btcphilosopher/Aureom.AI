"""Maker-checker engine. A sensitive operation is stored as a request and executed when enough other people approve it."""
from decimal import Decimal

from psycopg.types.json import Json

from .db import Db
from .errors import DomainError

EXECUTORS: dict[str, tuple] = {}


def operation(name: str, on_reject=None):
    """Register the function that carries out `name` after approval. It runs in the transaction of the final vote."""
    def register(fn):
        EXECUTORS[name] = (fn, on_reject)
        return fn
    return register


def request(db: Db, operation: str, entity_type: str, entity_id, title: str, permission: str, *, amount_pln=None, payload=None,
            required: int = 1, scope="BANK", customer_id=None) -> dict:
    if operation not in EXECUTORS:
        raise RuntimeError(f"no executor for {operation}")
    r = db.one("""INSERT INTO iam.approval_requests(operation, scope, customer_id, entity_type, entity_id, title, payload, amount_pln, permission, required, requested_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (operation, scope, customer_id, entity_type, str(entity_id), title, Json(payload or {}), amount_pln, permission, required, db.user_id))
    db.audit("approval.requested", entity_type, entity_id, operation=operation, request_id=r["id"], required=required, amount_pln=amount_pln)
    db.emit("approval.requested", r["id"], operation=operation, permission=permission)
    return r


def visible_filter(user) -> tuple[str, list]:
    if user.kind == "CUSTOMER":
        return "r.scope='CUSTOMER' AND r.customer_id=%s", [user.customer_id]
    return "r.scope='BANK' AND r.permission = ANY(%s)", [sorted(user.permissions)]


def vote(db: Db, request_id: int, decision: str, comment: str | None) -> dict:
    user = db.user
    r = db.need("SELECT * FROM iam.approval_requests WHERE id=%s FOR UPDATE", (request_id,))
    allowed = user.can(r["permission"]) and (
        (r["scope"] == "BANK" and user.kind == "STAFF") or (r["scope"] == "CUSTOMER" and user.customer_id == r["customer_id"]))
    if not allowed:
        raise DomainError("FORBIDDEN")
    if r["status"] != "PENDING":
        raise DomainError("INVALID_STATE", status=r["status"])
    if r["requested_by"] == user.user_id:
        raise DomainError("FOUR_EYES_VIOLATION")
    if db.val("SELECT 1 FROM iam.approval_votes WHERE request_id=%s AND user_id=%s", (request_id, user.user_id)):
        raise DomainError("ALREADY_VOTED")
    if decision == "APPROVE" and r["amount_pln"] is not None and r["amount_pln"] > user.approval_limit:
        raise DomainError("APPROVAL_LIMIT_EXCEEDED", limit=user.approval_limit)
    db.insert("iam.approval_votes", request_id=request_id, user_id=user.user_id, decision=decision, comment=comment)
    db.audit("approval." + decision.lower(), r["entity_type"], r["entity_id"], operation=r["operation"], request_id=request_id, comment=comment)
    execute, on_reject = EXECUTORS[r["operation"]]
    result = None
    if decision == "REJECT":
        r = db.one("UPDATE iam.approval_requests SET status='REJECTED', decided_at=now() WHERE id=%s RETURNING *", (request_id,))
        if on_reject:
            on_reject(db, r, comment)
    elif db.val("SELECT count(*) FROM iam.approval_votes WHERE request_id=%s AND decision='APPROVE'", (request_id,)) >= r["required"]:
        r = db.one("UPDATE iam.approval_requests SET status='APPROVED', decided_at=now() WHERE id=%s RETURNING *", (request_id,))
        result = execute(db, r)
    return {**r, "result": result if isinstance(result, (dict, type(None))) else None}


def tiers(amount: Decimal, *steps: tuple[int, int]) -> int:
    """Number of approvals for an amount, e.g. tiers(x, (0, 1), (1_000_000, 2))."""
    return max(n for threshold, n in steps if amount >= threshold)

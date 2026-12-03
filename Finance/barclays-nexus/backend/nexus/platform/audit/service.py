"""Tamper-evident audit trail.

Two ways to write:

* ``record`` — inside the caller's transaction, so the audit entry commits or rolls back *with* the business
  change it describes (no orphan "success" entries for changes that never happened).
* ``record_failure`` — for denied or failed attempts. The request transaction is about to roll back, so the
  entry is queued on the request context and written in a fresh transaction after rollback
  (see ``nexus.core.db.get_db`` and ``flush_failure_audits``). Outside a request it is written immediately.

Hash chaining is serialised with a transaction-scoped advisory lock. Callers should therefore audit
*after* taking any row locks, to keep lock ordering consistent and the hold time short.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from nexus.core import clock, context
from nexus.core.context import Actor
from nexus.platform.audit.models import AuditEvent

GENESIS_HASH = "0" * 64
_CHAIN_LOCK_KEY = 0x4E455855  # "NEXU"


def _canonical(e: AuditEvent) -> str:
    body = {
        "id": e.id,
        "occurred_at": e.occurred_at.astimezone(UTC).isoformat(),
        "actor_user_id": str(e.actor_user_id) if e.actor_user_id else None,
        "actor_username": e.actor_username,
        "session_id": str(e.session_id) if e.session_id else None,
        "action": e.action,
        "resource_type": e.resource_type,
        "resource_id": e.resource_id,
        "resource_ref": e.resource_ref,
        "outcome": e.outcome,
        "ip": e.ip,
        "request_id": e.request_id,
        "details": e.details or {},
        "prev_hash": e.prev_hash,
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(e: AuditEvent) -> str:
    return hashlib.sha256(_canonical(e).encode()).hexdigest()


def _jsonable(value: Any) -> Any:
    """Round-trip through JSON so what we hash is exactly what JSONB will return."""
    return json.loads(json.dumps(value or {}, default=str))


def record(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID | None = None,
    resource_ref: str | None = None,
    actor: Actor | None = None,
    outcome: str = "SUCCESS",
    details: dict[str, Any] | None = None,
    actor_override: tuple[uuid.UUID | None, str | None] | None = None,
) -> AuditEvent:
    ctx = context.current()
    actor = actor or (ctx.actor if ctx else None)
    if actor_override is not None:
        actor_id, actor_name = actor_override
    else:
        actor_id, actor_name = (actor.user_id, actor.username) if actor else (None, "system")

    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK_KEY})
    prev = db.execute(select(AuditEvent.hash).order_by(AuditEvent.id.desc()).limit(1)).scalar()
    event = AuditEvent(
        id=db.execute(text("SELECT nextval('audit.audit_event_id_seq')")).scalar_one(),
        occurred_at=clock.now(),
        actor_user_id=actor_id,
        actor_username=actor_name,
        session_id=actor.session_id if actor else None,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        resource_ref=resource_ref,
        outcome=outcome,
        ip=ctx.ip if ctx else None,
        request_id=ctx.request_id if ctx else None,
        details=_jsonable(details),
        prev_hash=prev or GENESIS_HASH,
    )
    event.hash = compute_hash(event)
    db.add(event)
    db.flush()
    return event


def record_failure(
    *,
    action: str,
    resource_type: str,
    outcome: str = "DENIED",
    resource_id: str | uuid.UUID | None = None,
    resource_ref: str | None = None,
    details: dict[str, Any] | None = None,
    actor: Actor | None = None,
) -> None:
    entry = dict(
        action=action, resource_type=resource_type, outcome=outcome, resource_id=resource_id,
        resource_ref=resource_ref, details=details, actor=actor,
    )
    ctx = context.current()
    if ctx is not None:
        ctx.pending_failure_audits.append(entry)
        return
    _write_independent([entry])


def flush_failure_audits() -> None:
    """Write queued failure audits in their own transaction (called after the request transaction ends)."""
    ctx = context.current()
    if ctx is None or not ctx.pending_failure_audits:
        return
    entries, ctx.pending_failure_audits = ctx.pending_failure_audits, []
    _write_independent(entries)


def _write_independent(entries: list[dict[str, Any]]) -> None:
    from nexus.core.db import session_factory

    with session_factory()() as db:
        for entry in entries:
            record(db, **entry)
        db.commit()


@dataclass
class ChainVerification:
    valid: bool
    events_checked: int
    head_hash: str
    first_invalid_id: int | None
    problem: str | None
    verified_at: datetime


def verify_chain(db: Session) -> ChainVerification:
    prev = GENESIS_HASH
    count = 0
    stream = db.execute(select(AuditEvent).order_by(AuditEvent.id).execution_options(yield_per=1000)).scalars()
    for e in stream:
        count += 1
        if e.prev_hash != prev:
            return ChainVerification(False, count, prev, e.id, "prev_hash does not link to preceding entry", clock.now())
        if compute_hash(e) != e.hash:
            return ChainVerification(False, count, prev, e.id, "entry content does not match its hash", clock.now())
        prev = e.hash
    return ChainVerification(True, count, prev, None, None, clock.now())


def count_events(db: Session) -> int:
    return db.execute(select(func.count()).select_from(AuditEvent)).scalar_one()

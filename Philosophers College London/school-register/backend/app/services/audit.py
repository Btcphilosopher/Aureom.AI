"""Tamper-evident audit logging.

Each entry stores the SHA-256 of (previous entry hash + canonical entry content).
Inserts are serialised with a transaction-scoped advisory lock so the chain is linear.
The table itself is append-only (UPDATE/DELETE rejected by trigger, see migration).
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import models as m

_LOCK_KEY = 0x5C1_0A0D  # arbitrary constant for pg_advisory_xact_lock


def _canonical(entry: dict[str, Any]) -> str:
    return json.dumps(entry, sort_keys=True, default=str, separators=(",", ":"))


def compute_hash(prev_hash: str | None, entry: dict[str, Any]) -> str:
    return hashlib.sha256(((prev_hash or "") + _canonical(entry)).encode("utf-8")).hexdigest()


def record(
    db: Session,
    principal,  # Principal | None
    action: str,
    entity_type: str,
    entity_id: Any = None,
    *,
    student_id: uuid.UUID | None = None,
    institution_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    purpose: str | None = None,
    actor_type: str | None = None,
) -> m.AuditLog:
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
    prev = db.scalar(select(m.AuditLog.entry_hash).order_by(m.AuditLog.id.desc()).limit(1))
    occurred = datetime.now(UTC)
    user = getattr(principal, "user", None)
    entry = {
        "occurred_at": occurred.isoformat(),
        "actor_type": actor_type or getattr(principal, "actor_type", None) or ("USER" if user else "SYSTEM"),
        "user_id": str(user.id) if user else None,
        "action": action,
        "entity_type": entity_type,
        "entity_id": str(entity_id) if entity_id is not None else None,
        "student_id": str(student_id) if student_id else None,
        "institution_id": str(institution_id) if institution_id else None,
        "purpose": purpose,
        "details": details or {},
    }
    log = m.AuditLog(
        occurred_at=occurred,
        actor_type=entry["actor_type"],
        user_id=user.id if user else None,
        user_email=user.email if user else None,
        action=action,
        entity_type=entity_type,
        entity_id=entry["entity_id"],
        student_id=student_id,
        institution_id=institution_id,
        purpose=purpose,
        ip_address=getattr(principal, "ip_address", None),
        details=json.loads(_canonical(details or {})),
        prev_hash=prev,
        entry_hash=compute_hash(prev, entry),
    )
    db.add(log)
    db.flush()
    return log


def verify_chain(db: Session, limit: int | None = None) -> dict[str, Any]:
    """Recompute the hash chain and report the first broken link, if any."""
    q = select(m.AuditLog).order_by(m.AuditLog.id)
    if limit:
        q = q.limit(limit)
    prev: str | None = None
    count = 0
    for log in db.scalars(q):
        entry = {
            "occurred_at": log.occurred_at.astimezone(UTC).isoformat(),
            "actor_type": log.actor_type,
            "user_id": str(log.user_id) if log.user_id else None,
            "action": log.action,
            "entity_type": log.entity_type,
            "entity_id": log.entity_id,
            "student_id": str(log.student_id) if log.student_id else None,
            "institution_id": str(log.institution_id) if log.institution_id else None,
            "purpose": log.purpose,
            "details": log.details,
        }
        if log.prev_hash != prev or compute_hash(prev, entry) != log.entry_hash:
            return {"valid": False, "checked": count, "broken_at_id": log.id}
        prev = log.entry_hash
        count += 1
    return {"valid": True, "checked": count, "broken_at_id": None}

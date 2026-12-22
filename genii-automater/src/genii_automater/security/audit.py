"""Hash-chained audit trail."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..storage.database import Database
from ..storage.models import AuditEvent, utcnow
from .secrets import redact

GENESIS = "0" * 64


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def _digest(prev: str, org_id: str, seq: int, at: datetime, body: dict[str, Any]) -> str:
    material = canonical({"prev": prev, "org": org_id, "seq": seq, "at": at.isoformat(), **body})
    return hashlib.sha256(material.encode()).hexdigest()


class AuditLog:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        org_id: str,
        actor: str,
        action: str,
        *,
        execution_id: str | None = None,
        step_key: str | None = None,
        level: int | None = None,
        session: Session | None = None,
        **detail: Any,
    ) -> None:
        """Append an event. Pass ``session`` to commit it atomically with the change it describes."""
        if session is None:
            with self._db.session() as own:
                self._append(own, org_id, actor, action, execution_id, step_key, level, detail)
        else:
            self._append(session, org_id, actor, action, execution_id, step_key, level, detail)

    def _append(
        self,
        s: Session,
        org_id: str,
        actor: str,
        action: str,
        execution_id: str | None,
        step_key: str | None,
        level: int | None,
        detail: dict[str, Any],
    ) -> None:
        if not self._db.is_sqlite:  # SQLite already holds the write lock (BEGIN IMMEDIATE)
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"audit:{org_id}"})
        last = s.execute(
            select(AuditEvent.seq, AuditEvent.hash)
            .where(AuditEvent.org_id == org_id)
            .order_by(AuditEvent.seq.desc())
            .limit(1)
        ).first()
        seq, prev = (last.seq + 1, last.hash) if last else (1, GENESIS)
        at = utcnow()
        clean = json.loads(canonical(redact(detail)))
        body = {
            "actor": actor,
            "action": action,
            "execution_id": execution_id,
            "step_key": step_key,
            "level": level,
            "detail": clean,
        }
        s.add(
            AuditEvent(org_id=org_id, seq=seq, at=at, prev_hash=prev, hash=_digest(prev, org_id, seq, at, body), **body)
        )
        s.flush()

    def verify(self, org_id: str) -> dict[str, Any]:
        """Recompute the chain. Reports the first sequence number that does not check out."""
        prev, expected_seq, count = GENESIS, 1, 0
        with self._db.session() as s:
            rows = s.scalars(select(AuditEvent).where(AuditEvent.org_id == org_id).order_by(AuditEvent.seq))
            for r in rows:
                body = {
                    "actor": r.actor,
                    "action": r.action,
                    "execution_id": r.execution_id,
                    "step_key": r.step_key,
                    "level": r.level,
                    "detail": r.detail,
                }
                if r.seq != expected_seq or r.prev_hash != prev or r.hash != _digest(prev, org_id, r.seq, r.at, body):
                    return {"intact": False, "events": count, "first_bad_seq": expected_seq}
                prev, expected_seq, count = r.hash, expected_seq + 1, count + 1
        return {"intact": True, "events": count, "head": prev}

    def events(
        self, org_id: str, *, execution_id: str | None = None, limit: int = 200, before: int | None = None
    ) -> list[dict[str, Any]]:
        q = select(AuditEvent).where(AuditEvent.org_id == org_id)
        if execution_id:
            q = q.where(AuditEvent.execution_id == execution_id)
        if before:
            q = q.where(AuditEvent.seq < before)
        with self._db.session() as s:
            rows: Sequence[AuditEvent] = s.scalars(q.order_by(AuditEvent.seq.desc()).limit(limit)).all()
            return [
                {
                    "seq": r.seq,
                    "at": r.at.isoformat(),
                    "actor": r.actor,
                    "action": r.action,
                    "execution_id": r.execution_id,
                    "step_key": r.step_key,
                    "level": r.level,
                    "detail": r.detail,
                    "hash": r.hash,
                }
                for r in rows
            ]

    def count(self, org_id: str) -> int:
        with self._db.session() as s:
            return s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.org_id == org_id)) or 0

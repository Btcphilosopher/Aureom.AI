"""Pending questions: approve exactly this action, or supply missing information."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select

from ..config import Settings
from ..core.errors import NotFound
from ..security.audit import AuditLog
from ..security.secrets import redact
from ..storage.database import Database
from ..storage.models import Approval, Automation, Execution, new_id, utcnow


def as_dict(a: Approval, automation: str = "") -> dict[str, Any]:
    return {
        "id": a.id, "execution_id": a.execution_id, "automation": automation, "step_key": a.step_key, "kind": a.kind,
        "operation": a.operation, "level": a.level, "title": a.title, "preview": a.preview, "state": a.state,
        "requested_by": a.requested_by, "created_at": a.created_at.isoformat(),
        "expires_at": a.expires_at.isoformat() if a.expires_at else None, "decided_by": a.decided_by,
        "decided_at": a.decided_at.isoformat() if a.decided_at else None, "reason": a.reason, "covers": sorted(a.grants),
    }  # fmt: skip


class ApprovalQueue:
    def __init__(self, db: Database, settings: Settings, audit: AuditLog) -> None:
        self.db, self.settings, self.audit = db, settings, audit

    def request(
        self, *, org_id: str, execution_id: str, step_key: str, kind: str, operation: str, level: int, title: str,
        preview: dict[str, Any], grants: dict[str, str], requested_by: str,
    ) -> str:  # fmt: skip
        now = utcnow()
        with self.db.session() as s:
            row = Approval(
                id=new_id("apr"), org_id=org_id, execution_id=execution_id, step_key=step_key, kind=kind, operation=operation,
                level=level, title=title[:300], preview=redact(preview), grants=grants, requested_by=requested_by,
                expires_at=now + timedelta(hours=self.settings.approval_ttl_hours) if kind == "approval" else None,
            )  # fmt: skip
            s.add(row)
            self.audit.record(
                org_id, "genii", f"{kind}.requested", execution_id=execution_id, step_key=step_key, level=level, session=s,
                approval_id=row.id, title=title, grants=grants,
            )  # fmt: skip
            return row.id

    def latest(
        self, execution_id: str, step_key: str, kind: str | None = None, operation: str | None = None
    ) -> Approval | None:
        q = select(Approval).where(Approval.execution_id == execution_id, Approval.step_key == step_key)
        if kind:
            q = q.where(Approval.kind == kind)
        if operation:
            q = q.where(Approval.operation == operation)
        with self.db.session() as s:
            return s.scalar(q.order_by(Approval.id.desc()).limit(1))

    def grant(self, execution_id: str, step_key: str, digest: str) -> Approval | None:
        """An approved, unexpired decision that covers exactly this payload."""
        with self.db.session() as s:
            rows = s.scalars(select(Approval).where(Approval.execution_id == execution_id, Approval.state == "approved", Approval.kind == "approval"))  # fmt: skip
            return next((r for r in rows if r.grants.get(step_key) == digest), None)

    def list(self, org_id: str, *, state: str | None = "pending", execution_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:  # fmt: skip
        q = (
            select(Approval, Automation.name)
            .join(Execution, Execution.id == Approval.execution_id)
            .join(Automation, Automation.id == Execution.automation_id)
            .where(Approval.org_id == org_id)
        )
        if state:
            q = q.where(Approval.state == state)
        if execution_id:
            q = q.where(Approval.execution_id == execution_id)
        with self.db.session() as s:
            return [as_dict(a, name) for a, name in s.execute(q.order_by(Approval.created_at.desc()).limit(limit))]

    def get(self, org_id: str, approval_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            row = s.scalar(select(Approval).where(Approval.org_id == org_id, Approval.id == approval_id))
            if row is None:
                raise NotFound("no such approval request")
            name = s.scalar(select(Automation.name).join(Execution, Execution.automation_id == Automation.id).where(Execution.id == row.execution_id))  # fmt: skip
            return as_dict(row, name or "")

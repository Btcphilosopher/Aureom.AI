"""Finding work that nobody is doing any more, and clearing out what need not be kept."""

from __future__ import annotations

import shutil
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, or_, select

from ..core.runtime import Runtime
from ..core.state import TERMINAL, ExecutionState
from ..storage.models import (
    Approval,
    DocumentRecord,
    Execution,
    Notification,
    ProcessEvent,
    StepRecord,
    utcnow,
)


def orphans(rt: Runtime, *, queued_for: float = 30.0) -> list[str]:
    """Runs whose worker disappeared, and queued runs that no worker picked up (a restart, a lost message)."""
    now = utcnow()
    with rt.db.session() as s:
        return list(s.scalars(select(Execution.id).where(or_(
            (Execution.state == ExecutionState.RUNNING) & (Execution.lease_expires_at < now),
            (Execution.state.in_([ExecutionState.PENDING, ExecutionState.INTERRUPTED])) & (Execution.created_at < now - timedelta(seconds=queued_for)),
        ))))  # fmt: skip


def expire_approvals(rt: Runtime) -> list[str]:
    """Approvals left unanswered too long lapse. Their runs look again and ask anew."""
    ready = []
    with rt.db.session() as s:
        rows = s.scalars(select(Approval).where(Approval.state == "pending", Approval.expires_at < utcnow())).all()
        for a in rows:
            a.state = "expired"
            rt.audit.record(
                a.org_id,
                "genii",
                "approval.expired",
                execution_id=a.execution_id,
                step_key=a.step_key,
                level=a.level,
                session=s,
                approval_id=a.id,
            )
            ex = s.get(Execution, a.execution_id)
            if ex and ExecutionState(ex.state).waiting:
                ex.state = ExecutionState.PAUSED
                ex.error = {
                    "code": "approval_expired",
                    "message": f"nobody answered '{a.title}' in time; resume the run to be asked again",
                }
                ready.append(ex.id)
    return ready


def apply_retention(rt: Runtime, days: int | None = None) -> dict[str, Any]:
    """Delete the working data of old finished runs. The audit trail itself is kept."""
    limit = utcnow() - timedelta(days=days if days is not None else rt.settings.retention_days)
    removed: dict[str, int] = {}
    with rt.db.session() as s:
        rows = s.scalars(select(Execution).where(Execution.state.in_(TERMINAL), Execution.finished_at < limit, Execution.outputs.is_not(None) | Execution.output_dir.is_not(None))).all()  # fmt: skip
        for ex in rows:
            workspace = rt.workspace(ex.org_id, ex.project_id)
            folder = workspace.runs / ex.id
            if folder.is_dir():
                shutil.rmtree(folder)
            s.execute(delete(DocumentRecord).where(DocumentRecord.execution_id == ex.id))
            for step in s.scalars(select(StepRecord).where(StepRecord.execution_id == ex.id)):
                step.params = step.output = step.undo = None
            for a in s.scalars(select(Approval).where(Approval.execution_id == ex.id)):
                a.preview, a.response = {"removed": "retention period ended"}, None
            ex.inputs, ex.outputs, ex.output_dir = {}, None, None
            removed[ex.org_id] = removed.get(ex.org_id, 0) + 1
        # Files prepared by single requests outside a workflow, kept in runs/direct-<user>.
        for folder in rt.settings.workspaces_dir.glob("*/*/runs/direct-*"):
            for f in folder.rglob("*"):
                if f.is_file() and f.stat().st_mtime < limit.timestamp():
                    f.unlink()
        s.execute(
            delete(DocumentRecord).where(
                DocumentRecord.execution_id.startswith("direct-"), DocumentRecord.created_at < limit
            )
        )
        s.execute(delete(Notification).where(Notification.created_at < limit))
        s.execute(delete(ProcessEvent).where(ProcessEvent.ended_at < limit))
        for org_id, n in removed.items():
            rt.audit.record(org_id, "genii", "retention.applied", session=s, runs=n, older_than=limit.isoformat())
    return {"runs": sum(removed.values()), "older_than": limit.isoformat()}

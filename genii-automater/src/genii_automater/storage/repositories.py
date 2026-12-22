"""Accounts and the figures the control centre shows. Every query is limited to one organisation."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from ..core.errors import Conflict, NotFound, ValidationFailed
from ..core.state import ExecutionState
from ..security.permissions import ROLE_SCOPES, Identity
from .database import Database
from .models import (
    ApiToken,
    Approval,
    Automation,
    ConnectorConfig,
    DocumentRecord,
    Execution,
    Notification,
    Organisation,
    User,
    new_id,
    utcnow,
)


class Accounts:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create_org(self, name: str) -> str:
        with self.db.session() as s:
            row = Organisation(id=new_id("org"), name=name)
            s.add(row)
            return row.id

    def create_user(self, org_id: str, email: str, name: str, role: str, password_hash: str | None = None) -> Identity:
        if role not in ROLE_SCOPES:
            raise ValidationFailed(f"the role must be one of {', '.join(ROLE_SCOPES)}")
        email = email.strip().lower()
        if "@" not in email:
            raise ValidationFailed("enter an email address")
        with self.db.session() as s:
            if s.scalar(select(User.id).where(User.email == email)):
                raise Conflict("there is already an account with this email address")
            row = User(id=new_id("usr"), org_id=org_id, email=email, name=name, role=role, password_hash=password_hash)
            s.add(row)
            return Identity.for_role(row.id, org_id, role, name, email)

    def user(self, org_id: str, user_id: str) -> User:
        with self.db.session() as s:
            row = s.scalar(select(User).where(User.org_id == org_id, User.id == user_id))
            if row is None:
                raise NotFound("no such user")
            return row

    def users(self, org_id: str) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.scalars(select(User).where(User.org_id == org_id).order_by(User.created_at))
            return [
                {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "disabled": u.disabled} for u in rows
            ]

    def change_user(self, org_id: str, user_id: str, *, role: str | None = None, disabled: bool | None = None) -> None:
        if role is not None and role not in ROLE_SCOPES:
            raise ValidationFailed(f"the role must be one of {', '.join(ROLE_SCOPES)}")
        with self.db.session() as s:
            row = s.scalar(select(User).where(User.org_id == org_id, User.id == user_id))
            if row is None:
                raise NotFound("no such user")
            row.role = role or row.role
            row.disabled = row.disabled if disabled is None else disabled
            s.flush()
            admins = s.scalar(
                select(func.count()).where(User.org_id == org_id, User.role == "admin", User.disabled.is_(False))
            )
            if not admins:
                raise Conflict("an organisation needs at least one active administrator")
            if row.disabled:
                for t in s.scalars(select(ApiToken).where(ApiToken.user_id == user_id)):
                    t.revoked = True

    def local_operator(self) -> Identity:
        """The person at the keyboard of a local installation: the first administrator, created if needed."""
        with self.db.session() as s:
            u = s.scalar(
                select(User).where(User.role == "admin", User.disabled.is_(False)).order_by(User.created_at).limit(1)
            )
            if u:
                return Identity.for_role(u.id, u.org_id, u.role, u.name, u.email)
        return self.create_user(self.create_org("My organisation"), "operator@localhost", "Local operator", "admin")


def overview(db: Database, org_id: str, *, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    since = now - timedelta(days=days)
    real = (Execution.org_id == org_id, Execution.test_mode.is_(False))
    with db.session() as s:
        states = dict(
            s.execute(
                select(Execution.state, func.count())
                .where(*real, Execution.created_at > since)
                .group_by(Execution.state)
            ).all()
        )  # type: ignore[arg-type]
        live = dict(s.execute(select(Execution.state, func.count()).where(*real, Execution.state.not_in(["completed", "failed", "cancelled", "rejected"])).group_by(Execution.state)).all())  # type: ignore[arg-type]  # fmt: skip
        average = s.scalar(
            select(func.avg(Execution.active_seconds)).where(
                *real, Execution.state == "completed", Execution.finished_at > since
            )
        )
        finished = s.execute(select(Execution.finished_at, Execution.state, Execution.active_seconds, Automation.manual_minutes).join(Automation, Automation.id == Execution.automation_id)
                             .where(*real, Execution.finished_at > since)).all()  # fmt: skip
        documents = dict(s.execute(select(DocumentRecord.kind, func.count()).where(DocumentRecord.org_id == org_id, DocumentRecord.created_at > since).group_by(DocumentRecord.kind)).all())  # type: ignore[arg-type]  # fmt: skip
        pending = dict(s.execute(select(Approval.kind, func.count()).where(Approval.org_id == org_id, Approval.state == "pending").group_by(Approval.kind)).all())  # type: ignore[arg-type]  # fmt: skip
        automations = s.scalar(
            select(func.count()).where(
                Automation.org_id == org_id,
                Automation.archived.is_(False),
                Automation.enabled,
                Automation.plan_approved,
            )
        )
        plans = s.scalar(
            select(func.count()).where(
                Automation.org_id == org_id, Automation.archived.is_(False), Automation.plan_approved.is_(False)
            )
        )
        connectors = [{"name": n, "kind": k, "status": st} for n, k, st in s.execute(select(ConnectorConfig.name, ConnectorConfig.kind, ConnectorConfig.status).where(ConnectorConfig.org_id == org_id).order_by(ConnectorConfig.name))]  # fmt: skip
        upcoming = [{"id": i, "name": n, "at": at.isoformat()} for i, n, at in s.execute(select(Automation.id, Automation.name, Automation.next_run_at).where(Automation.org_id == org_id, Automation.next_run_at.is_not(None)).order_by(Automation.next_run_at).limit(5)) if at]  # fmt: skip
    daily = {(since + timedelta(days=i)).date().isoformat(): {"completed": 0, "failed": 0} for i in range(1, days + 1)}
    saved = counted = 0.0
    for at, state, seconds, minutes in finished:
        if at and at.date().isoformat() in daily and state in ("completed", "failed"):
            daily[at.date().isoformat()][state] += 1
        if state == ExecutionState.COMPLETED and minutes:
            saved += max(minutes - (seconds or 0) / 60, 0)
            counted += 1
    return {
        "days": days, "active_automations": automations or 0, "plans_to_review": plans or 0, "running": live.get("running", 0) + live.get("pending", 0),
        "paused": live.get("paused", 0), "completed": states.get("completed", 0), "failed": states.get("failed", 0),
        "rejected": states.get("rejected", 0), "pending_approvals": pending.get("approval", 0), "awaiting_input": pending.get("input", 0),
        "average_seconds": round(float(average), 1) if average is not None else None,
        # Only runs whose automation states how long the work takes by hand are counted.
        "minutes_saved": round(saved, 1), "minutes_saved_runs": int(counted),
        "documents": sum(n for k, n in documents.items() if k != "form"), "forms": documents.get("form", 0), "connectors": connectors,
        "upcoming": upcoming, "daily": [{"date": d, **v} for d, v in daily.items()],
    }  # fmt: skip


def notifications(db: Database, org_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    with db.session() as s:
        rows = s.scalars(
            select(Notification)
            .where(Notification.org_id == org_id)
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
        return [
            {"id": n.id, "title": n.title, "body": n.body, "level": n.level, "execution_id": n.execution_id, "read": n.read, "at": n.created_at.isoformat()}
            for n in rows
        ]  # fmt: skip


def documents(db: Database, org_id: str, *, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    q = select(DocumentRecord).where(DocumentRecord.org_id == org_id)
    if kind:
        q = q.where(DocumentRecord.kind == kind)
    with db.session() as s:
        return [
            {"id": d.id, "name": d.name, "type": d.doc_type, "kind": d.kind, "status": d.status, "confidence": d.confidence, "data": d.data,
             "sha256": d.sha256, "execution_id": d.execution_id, "project_id": d.project_id, "at": d.created_at.isoformat()}
            for d in s.scalars(q.order_by(DocumentRecord.created_at.desc()).limit(limit))
        ]  # fmt: skip

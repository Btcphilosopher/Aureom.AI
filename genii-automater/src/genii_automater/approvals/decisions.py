"""Recording what a person decided, and letting the waiting run carry on."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from ..config import Settings
from ..core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from ..core.state import ExecutionState, check_transition
from ..documents.values import parse_date, parse_number
from ..security.audit import AuditLog
from ..security.permissions import Identity, Scope
from ..security.secrets import redact
from ..storage.database import Database
from ..storage.models import Approval, Execution, utcnow
from .policies import may_decide


class DecisionService:
    def __init__(self, db: Database, settings: Settings, audit: AuditLog) -> None:
        self.db, self.settings, self.audit = db, settings, audit

    def decide(
        self, identity: Identity, approval_id: str, *, approve: bool, reason: str = "", response: dict[str, Any] | None = None,
    ) -> tuple[str, bool]:  # fmt: skip
        """Returns the execution id and whether it is now ready to run again."""
        response = response or {}
        with self.db.session() as s:
            row = s.scalar(
                select(Approval).where(Approval.org_id == identity.org_id, Approval.id == approval_id).with_for_update()
            )
            if row is None:
                raise NotFound("no such approval request")
            execution = s.scalar(select(Execution).where(Execution.id == row.execution_id).with_for_update())
            assert execution is not None
            if row.state != "pending":
                raise Conflict(f"this request was already {row.state}")
            if row.expires_at and row.expires_at < utcnow():
                raise Conflict("this request has expired; run the step again to create a new one")
            if row.kind == "approval":
                if problem := may_decide(
                    identity, requested_by=execution.run_as, level=row.level, settings=self.settings
                ):
                    raise PermissionDenied(problem)
                if approve:
                    _require_attestations(row.preview, response)
            else:
                if not identity.has(Scope.AUTOMATION_RUN):
                    raise PermissionDenied("your role cannot answer questions from a run")
                if approve:
                    response = check_answers(row.preview.get("fields") or [], response)
            if not approve and not reason.strip():
                raise ValidationFailed("give a reason for rejecting")
            row.state = ("approved" if row.kind == "approval" else "answered") if approve else "rejected"
            row.decided_by, row.decided_at, row.reason, row.response = (
                identity.user_id,
                utcnow(),
                reason or None,
                response,
            )
            self.audit.record(
                identity.org_id, identity.user_id, f"{row.kind}.{row.state}", execution_id=row.execution_id, step_key=row.step_key,
                level=row.level, session=s, approval_id=row.id, reason=reason, response=redact(response), grants=row.grants,
            )  # fmt: skip
            state = ExecutionState(execution.state)
            if state.waiting:
                execution.state = check_transition(state, ExecutionState.PENDING)
                return execution.id, True
            return execution.id, False


def _require_attestations(preview: dict[str, Any], response: dict[str, Any]) -> None:
    given = response.get("attestations") or {}
    missing = [
        a["wording"] for a in preview.get("attestations") or [] if a.get("required") and not given.get(a["field"])
    ]
    if missing:
        raise ValidationFailed("confirm each declaration yourself before approving", missing=missing)
    unknown = set(given) - {a["field"] for a in preview.get("attestations") or []}
    if unknown:
        raise ValidationFailed(f"this request has no declaration called {', '.join(sorted(unknown))}")


def check_answers(fields: list[dict[str, Any]], answers: dict[str, Any]) -> dict[str, Any]:
    """Validate a person's answers against the questions that were asked."""
    known = {f["name"]: f for f in fields}
    if unknown := set(answers) - set(known):
        raise ValidationFailed(f"there is no question called {', '.join(sorted(unknown))}")
    problems = {}
    for name, f in known.items():
        value = answers.get(name)
        if value in (None, ""):
            if f.get("required", True):
                problems[name] = "an answer is needed"
            continue
        kind, options = f.get("type", "text"), f.get("options") or []
        allowed = {str(o["value"]) for o in options}
        if options and any(str(v) not in allowed for v in (value if isinstance(value, list) else [value])):
            problems[name] = "choose one of the options"
        elif kind == "date" and parse_date(str(value)) is None:
            problems[name] = "enter a date, for example 31 March 2027"
        elif kind in ("number", "integer", "currency") and parse_number(str(value)) is None:
            problems[name] = "enter a number"
    if problems:
        raise ValidationFailed(
            "; ".join(f"{known[n].get('label') or n}: {m}" for n, m in problems.items()), fields=problems
        )
    return {k: v for k, v in answers.items() if v not in (None, "")}

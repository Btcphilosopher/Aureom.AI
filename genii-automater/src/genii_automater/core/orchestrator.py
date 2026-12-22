"""The operations people and other programs perform on automations and runs.

Every entry point (API, command line, scheduler) goes through this class, so permission checks, state
rules and audit entries are the same for all of them.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import func, select

from ..documents.values import parse_date, parse_number
from ..security.audit import canonical
from ..security.permissions import ROLE_SCOPES, Identity, Scope
from ..security.secrets import redact
from ..storage.models import (
    Approval,
    Automation,
    AutomationVersion,
    CommitLedger,
    Execution,
    StepRecord,
    User,
    new_id,
    utcnow,
)
from ..workflows.builder import layout, validate
from ..workflows.definition import InputSpec, WorkflowDefinition
from ..workflows.nodes import StepContext, get_node
from .errors import Conflict, GeniiError, NotFound, PermissionDenied, ValidationFailed
from .runtime import Runtime
from .state import ExecutionState, StepState, check_transition


class Dispatcher(Protocol):
    def dispatch(self, execution_id: str) -> None: ...


def next_time(cron: str, tz: str, after: datetime) -> datetime:
    """The next run in the schedule's own time zone, so 09:00 stays 09:00 when the clocks change."""
    return croniter(cron, after.astimezone(ZoneInfo(tz))).get_next(datetime).astimezone(after.tzinfo)


def need(identity: Identity, *scopes: Scope) -> None:
    if not identity.has(*scopes):
        raise PermissionDenied(f"your role does not allow this ({', '.join(s.value for s in scopes)})")


class Orchestrator:
    def __init__(self, runtime: Runtime, dispatcher: Dispatcher) -> None:
        self.rt, self.dispatcher = runtime, dispatcher

    # --- automations ---

    def create(
        self, identity: Identity, definition: WorkflowDefinition | dict[str, Any], *, instruction: str | None = None, plan: dict[str, Any] | None = None,
        project_id: str = "default", default_inputs: dict[str, Any] | None = None, manual_minutes: float | None = None, approved: bool = True,
    ) -> dict[str, Any]:  # fmt: skip
        """Save a workflow. One that came from a plan stays inactive until a person approves the plan."""
        need(identity, Scope.AUTOMATION_EDIT)
        d = self._checked(definition)
        with self.rt.db.session() as s:
            row = Automation(
                id=new_id("aut"), org_id=identity.org_id, project_id=project_id, owner_id=identity.user_id, name=d.name, description=d.description,
                instruction=instruction, plan=plan, plan_approved=approved, default_inputs=default_inputs or {}, manual_minutes=manual_minutes,
            )  # fmt: skip
            s.add(row)
            s.flush()
            self._apply(row, d)
            s.add(
                AutomationVersion(
                    automation_id=row.id,
                    version=1,
                    definition=d.model_dump(mode="json"),
                    created_by=identity.user_id,
                    note="created",
                )
            )
            self.rt.audit.record(
                identity.org_id,
                identity.user_id,
                "automation.created",
                session=s,
                automation_id=row.id,
                name=d.name,
                instruction=instruction,
            )
        return self.automation(identity, row.id)

    @staticmethod
    def _checked(definition: WorkflowDefinition | dict[str, Any]) -> WorkflowDefinition:
        report = validate(definition)
        if not report.ok:
            raise ValidationFailed("the workflow is not valid: " + "; ".join(p.message for p in report.problems if p.severity == "error"),
                                   problems=[p.model_dump() for p in report.problems])  # fmt: skip
        d = WorkflowDefinition.model_validate(definition) if isinstance(definition, dict) else definition
        if any(n.position is None for n in d.nodes):
            layout(d)
        return d

    def _apply(self, row: Automation, d: WorkflowDefinition) -> None:
        row.name, row.description = d.name, d.description
        row.schedule_cron = d.schedule.cron if d.schedule else None
        row.schedule_tz = d.schedule.timezone if d.schedule else "UTC"
        row.trigger = d.trigger.model_dump(mode="json") if d.trigger else None
        row.trigger_state = None
        self._arm(row)

    def _arm(self, row: Automation) -> None:
        live = row.enabled and row.plan_approved and not row.archived
        row.next_run_at = (
            next_time(row.schedule_cron, row.schedule_tz, utcnow()) if row.schedule_cron and live else None
        )

    def _automation(self, s: Any, identity: Identity, automation_id: str, *, lock: bool = False) -> Automation:
        q = select(Automation).where(Automation.org_id == identity.org_id, Automation.id == automation_id)
        row: Automation | None = s.scalar(q.with_for_update() if lock else q)
        if row is None:
            raise NotFound("no such automation")
        return row

    def update(
        self, identity: Identity, automation_id: str, *, definition: dict[str, Any] | WorkflowDefinition | None = None, note: str = "",
        enabled: bool | None = None, default_inputs: dict[str, Any] | None = None, manual_minutes: float | None = None, base_version: int | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        need(identity, Scope.AUTOMATION_EDIT)
        d = self._checked(definition) if definition is not None else None
        with self.rt.db.session() as s:
            row = self._automation(s, identity, automation_id, lock=True)
            changes: dict[str, Any] = {}
            if d is not None:
                if base_version is not None and base_version != row.version:
                    raise Conflict(
                        f"someone saved version {row.version} in the meantime; reload before saving",
                        version=row.version,
                    )
                row.version += 1
                s.add(
                    AutomationVersion(
                        automation_id=row.id,
                        version=row.version,
                        definition=d.model_dump(mode="json"),
                        created_by=identity.user_id,
                        note=note,
                    )
                )
                self._apply(row, d)
                changes["version"] = row.version
            if enabled is not None:
                row.enabled = changes["enabled"] = enabled
            if default_inputs is not None:
                row.default_inputs = changes["default_inputs"] = default_inputs
            if manual_minutes is not None:
                row.manual_minutes = changes["manual_minutes"] = manual_minutes
            self._arm(row)
            self.rt.audit.record(
                identity.org_id,
                identity.user_id,
                "automation.updated",
                session=s,
                automation_id=row.id,
                note=note,
                **changes,
            )
        return self.automation(identity, automation_id)

    def decide_plan(self, identity: Identity, automation_id: str, *, approve: bool, reason: str = "") -> dict[str, Any]:
        """The go-ahead for a planned workflow. It allows the plan to run; Level 3 and 4 steps still ask when they come up."""
        need(identity, Scope.AUTOMATION_RUN)
        with self.rt.db.session() as s:
            row = self._automation(s, identity, automation_id, lock=True)
            if row.plan_approved and approve:
                return self._describe(s, row)
            if approve:
                row.plan_approved = True
            else:
                row.archived = True
            self._arm(row)
            self.rt.audit.record(
                identity.org_id,
                identity.user_id,
                "plan.approved" if approve else "plan.rejected",
                session=s,
                automation_id=row.id,
                reason=reason,
            )
            return self._describe(s, row)

    def archive(self, identity: Identity, automation_id: str) -> None:
        need(identity, Scope.AUTOMATION_EDIT)
        with self.rt.db.session() as s:
            row = self._automation(s, identity, automation_id, lock=True)
            row.archived, row.next_run_at = True, None
            self.rt.audit.record(
                identity.org_id, identity.user_id, "automation.archived", session=s, automation_id=row.id
            )

    def _describe(self, s: Any, row: Automation, *, full: bool = True) -> dict[str, Any]:
        last = s.scalar(
            select(Execution).where(Execution.automation_id == row.id).order_by(Execution.created_at.desc()).limit(1)
        )
        runs = dict(s.execute(select(Execution.state, func.count()).where(Execution.automation_id == row.id, Execution.test_mode.is_(False)).group_by(Execution.state)).all())  # fmt: skip
        out = {
            "id": row.id, "name": row.name, "description": row.description, "instruction": row.instruction, "project_id": row.project_id,
            "owner_id": row.owner_id, "version": row.version, "enabled": row.enabled, "plan_approved": row.plan_approved, "archived": row.archived,
            "default_inputs": row.default_inputs, "manual_minutes": row.manual_minutes, "schedule": {"cron": row.schedule_cron, "timezone": row.schedule_tz} if row.schedule_cron else None,
            "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None, "trigger": row.trigger, "runs": runs,
            "last_run": {"id": last.id, "state": last.state, "at": last.created_at.isoformat()} if last else None,
            "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat(),
        }  # fmt: skip
        if full:
            out["plan"] = row.plan
            out["definition"] = self._version(s, row.id, row.version).definition
        return out

    @staticmethod
    def _version(s: Any, automation_id: str, version: int) -> AutomationVersion:
        row: AutomationVersion | None = s.scalar(
            select(AutomationVersion).where(
                AutomationVersion.automation_id == automation_id, AutomationVersion.version == version
            )
        )
        if row is None:
            raise NotFound(f"no version {version}")
        return row

    def automation(self, identity: Identity, automation_id: str) -> dict[str, Any]:
        with self.rt.db.session() as s:
            return self._describe(s, self._automation(s, identity, automation_id))

    def automations(self, identity: Identity, *, include_archived: bool = False) -> list[dict[str, Any]]:
        q = select(Automation).where(Automation.org_id == identity.org_id)
        if not include_archived:
            q = q.where(Automation.archived.is_(False))
        with self.rt.db.session() as s:
            return [self._describe(s, r, full=False) for r in s.scalars(q.order_by(Automation.updated_at.desc()))]

    def versions(self, identity: Identity, automation_id: str) -> list[dict[str, Any]]:
        with self.rt.db.session() as s:
            self._automation(s, identity, automation_id)
            rows = s.scalars(
                select(AutomationVersion)
                .where(AutomationVersion.automation_id == automation_id)
                .order_by(AutomationVersion.version.desc())
            )
            return [
                {
                    "version": r.version,
                    "note": r.note,
                    "created_by": r.created_by,
                    "created_at": r.created_at.isoformat(),
                    "definition": r.definition,
                }
                for r in rows
            ]

    def restore(self, identity: Identity, automation_id: str, version: int) -> dict[str, Any]:
        """Bring an old version back as a new one; history is never rewritten."""
        with self.rt.db.session() as s:
            self._automation(s, identity, automation_id)
            definition = self._version(s, automation_id, version).definition
        return self.update(identity, automation_id, definition=definition, note=f"restored version {version}")

    # --- runs ---

    def start(
        self, identity: Identity, automation_id: str, inputs: dict[str, Any] | None = None, *, test_mode: bool = False, trigger: str = "manual",
        event: dict[str, Any] | None = None, dispatch: bool = True,
    ) -> dict[str, Any]:  # fmt: skip
        need(identity, Scope.AUTOMATION_RUN)
        with self.rt.db.session() as s:
            row = self._automation(s, identity, automation_id)
            if row.archived:
                raise Conflict("this automation has been archived")
            if not row.plan_approved and not test_mode:
                raise Conflict("approve the plan before running it")
            if not row.enabled and trigger != "manual":
                raise Conflict("this automation is switched off")
            definition = self._version(s, row.id, row.version).definition
            workspace = self.rt.workspace(row.org_id, row.project_id)
            values = check_inputs(
                WorkflowDefinition.model_validate(definition).inputs,
                {**row.default_inputs, **(inputs or {})},
                workspace,
            )
            if event:
                values["_trigger"] = event
            if identity.scopes != ROLE_SCOPES[identity.role]:  # a narrowed API key starts runs that are just as narrow
                values["_scopes"] = sorted(identity.scopes)
            ex = Execution(
                id=new_id("exe"), org_id=row.org_id, project_id=row.project_id, automation_id=row.id, version=row.version, definition=definition,
                inputs=json.loads(canonical(values)), trigger=trigger, run_as=identity.user_id, test_mode=test_mode, state=ExecutionState.PENDING,
            )  # fmt: skip
            s.add(ex)
            s.flush()
            self.rt.audit.record(
                row.org_id, identity.user_id, "execution.created", execution_id=ex.id, session=s, automation_id=row.id, version=row.version,
                trigger=trigger, test_mode=test_mode, inputs=redact(values),
            )  # fmt: skip
        if dispatch:
            self.dispatcher.dispatch(ex.id)
        return self.execution(identity, ex.id)

    def _execution(self, s: Any, identity: Identity, execution_id: str, *, lock: bool = False) -> Execution:
        q = select(Execution).where(Execution.org_id == identity.org_id, Execution.id == execution_id)
        row: Execution | None = s.scalar(q.with_for_update() if lock else q)
        if row is None:
            raise NotFound("no such execution")
        return row

    def pause(self, identity: Identity, execution_id: str) -> dict[str, Any]:
        """Stop after the steps now running. Waiting and queued runs pause at once."""
        need(identity, Scope.AUTOMATION_RUN)
        with self.rt.db.session() as s:
            ex = self._execution(s, identity, execution_id, lock=True)
            if ex.state == ExecutionState.RUNNING:
                ex.control = "pause"
            else:
                ex.state = check_transition(ex.state, ExecutionState.PAUSED)
            self.rt.audit.record(
                ex.org_id, identity.user_id, "execution.pause_requested", execution_id=ex.id, session=s
            )
        return self.execution(identity, execution_id)

    def resume(self, identity: Identity, execution_id: str) -> dict[str, Any]:
        """Continue a paused run, or try a failed one again from the step that failed. Finished steps are not repeated."""
        need(identity, Scope.AUTOMATION_RUN)
        with self.rt.db.session() as s:
            ex = self._execution(s, identity, execution_id, lock=True)
            if ex.state == ExecutionState.RUNNING and ex.control == "pause":
                ex.control = None
                return self._execution_dict(s, ex)
            if ex.state not in (ExecutionState.PAUSED, ExecutionState.FAILED, ExecutionState.INTERRUPTED):
                raise Conflict(f"a run that is {ex.state.replace('_', ' ')} cannot be resumed")
            if ex.state == ExecutionState.FAILED:
                ex.finished_at = ex.error = None
                ex.active_seconds = 0.0  # a retry gets the whole time allowance again
            ex.state = check_transition(ex.state, ExecutionState.PENDING)
            self.rt.audit.record(
                ex.org_id, identity.user_id, "execution.resume_requested", execution_id=ex.id, session=s
            )
        self.dispatcher.dispatch(execution_id)
        return self.execution(identity, execution_id)

    def cancel(self, identity: Identity, execution_id: str, reason: str = "") -> dict[str, Any]:
        need(identity, Scope.AUTOMATION_RUN)
        with self.rt.db.session() as s:
            ex = self._execution(s, identity, execution_id, lock=True)
            if ExecutionState(ex.state).terminal:
                raise Conflict(f"this run is already {ex.state}")
            if ex.state == ExecutionState.RUNNING:
                ex.control = "cancel"
            else:
                ex.state, ex.finished_at = check_transition(ex.state, ExecutionState.CANCELLED), utcnow()
                for a in s.scalars(select(Approval).where(Approval.execution_id == ex.id, Approval.state == "pending")):
                    a.state = "withdrawn"
            self.rt.audit.record(
                ex.org_id, identity.user_id, "execution.cancel_requested", execution_id=ex.id, session=s, reason=reason
            )
        return self.execution(identity, execution_id)

    def decide(self, identity: Identity, approval_id: str, *, approve: bool, reason: str = "", response: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
        execution_id, ready = self.rt.decisions.decide(
            identity, approval_id, approve=approve, reason=reason, response=response
        )
        if ready:
            self.dispatcher.dispatch(execution_id)
        return self.rt.approvals.get(identity.org_id, approval_id)

    # --- reading ---

    def _execution_dict(self, s: Any, ex: Execution) -> dict[str, Any]:
        name = s.scalar(select(Automation.name).where(Automation.id == ex.automation_id))
        user = s.scalar(select(User.name).where(User.id == ex.run_as))
        waited = (ex.finished_at or utcnow()) - (ex.started_at or ex.created_at)
        return {
            "id": ex.id, "automation_id": ex.automation_id, "automation": name, "version": ex.version, "state": ex.state, "control": ex.control,
            "trigger": ex.trigger, "test_mode": ex.test_mode, "run_as": user, "project_id": ex.project_id,
            "inputs": redact({k: v for k, v in ex.inputs.items() if not k.startswith("_")}), "outputs": ex.outputs, "completion": ex.completion,
            "error": ex.error, "output_dir": ex.output_dir, "created_at": ex.created_at.isoformat(), "started_at": ex.started_at.isoformat() if ex.started_at else None,
            "finished_at": ex.finished_at.isoformat() if ex.finished_at else None, "active_seconds": round(ex.active_seconds, 1), "elapsed_seconds": round(waited.total_seconds(), 1),
        }  # fmt: skip

    def execution(self, identity: Identity, execution_id: str, *, steps: bool = True) -> dict[str, Any]:
        with self.rt.db.session() as s:
            ex = self._execution(s, identity, execution_id)
            out = self._execution_dict(s, ex)
            if steps:
                out["definition"] = ex.definition
                out["steps"] = [
                    _step(r)
                    for r in s.scalars(
                        select(StepRecord).where(StepRecord.execution_id == ex.id).order_by(StepRecord.id)
                    )
                ]
        if steps:
            out["approvals"] = self.rt.approvals.list(identity.org_id, state=None, execution_id=execution_id)
        return out

    def executions(self, identity: Identity, *, automation_id: str | None = None, state: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:  # fmt: skip
        q = select(Execution).where(Execution.org_id == identity.org_id)
        if automation_id:
            q = q.where(Execution.automation_id == automation_id)
        if state:
            q = q.where(Execution.state.in_(state.split(",")))
        with self.rt.db.session() as s:
            return [
                self._execution_dict(s, ex)
                for ex in s.scalars(q.order_by(Execution.created_at.desc()).limit(limit).offset(offset))
            ]

    # --- undoing ---

    async def roll_back(self, identity: Identity, execution_id: str) -> dict[str, Any]:
        """Reverse, newest first, every completed step that can be reversed. Says plainly what cannot be."""
        need(identity, Scope.APPROVE, Scope.AUTOMATION_RUN)
        with self.rt.db.session() as s:
            ex = self._execution(s, identity, execution_id)
            if not ExecutionState(ex.state).terminal:
                raise Conflict("cancel the run, or let it finish, before undoing it")
            rows = list(s.scalars(select(StepRecord).where(StepRecord.execution_id == ex.id, StepRecord.state == StepState.COMPLETED, StepRecord.level >= 3).order_by(StepRecord.id.desc())))  # fmt: skip
        workspace = self.rt.workspace(ex.org_id, ex.project_id)
        done: list[dict[str, Any]] = []
        for r in rows:
            if (r.output or {}).get("simulated"):
                continue
            if not r.undo:
                done.append({"step": r.name, "undone": False, "detail": "this step cannot be undone automatically"})
                continue
            ctx = StepContext(self.rt, identity, ex.project_id, ex.id, r.step_key, workspace, workspace.run_dir(ex.id))
            try:
                detail = await get_node(r.node_type).undo(r.undo, ctx)
            except GeniiError as exc:
                done.append({"step": r.name, "undone": False, "detail": exc.message})
                continue
            with self.rt.db.session() as s:
                s.get_one(StepRecord, r.id).state = StepState.ROLLED_BACK
                for entry in s.scalars(
                    select(CommitLedger).where(CommitLedger.execution_id == ex.id, CommitLedger.step_key == r.step_key)
                ):
                    entry.state = "failed"  # the act no longer stands, so it may be done again
                self.rt.audit.record(
                    ex.org_id,
                    identity.user_id,
                    "step.rolled_back",
                    execution_id=ex.id,
                    step_key=r.step_key,
                    level=r.level,
                    session=s,
                    result=detail,
                )
            done.append({"step": r.name, "undone": True, "detail": detail})
        return {"execution_id": execution_id, "steps": done, "undone": sum(d["undone"] for d in done)}


def _step(r: StepRecord) -> dict[str, Any]:
    return {
        "key": r.step_key, "node_id": r.node_id, "type": r.node_type, "name": r.name, "application": r.application, "level": r.level, "state": r.state,
        "attempts": r.attempts, "params": r.params, "output": redact(r.output), "port": r.port, "verification": r.verification, "error": r.error,
        "progress": r.progress, "started_at": r.started_at.isoformat() if r.started_at else None, "reversible": bool(r.undo),
        "finished_at": r.finished_at.isoformat() if r.finished_at else None, "duration": r.duration,
    }  # fmt: skip


def check_inputs(specs: list[InputSpec], given: dict[str, Any], workspace: Any) -> dict[str, Any]:
    """Coerce and check the values a run starts with, before anything happens."""
    known = {i.name: i for i in specs}
    if unknown := set(given) - set(known):
        raise ValidationFailed(f"this automation has no input called {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    problems = []
    for name, spec in known.items():
        value = given.get(name, spec.default)
        if value in (None, "", []):
            if spec.required:
                problems.append(f"{spec.label or name}: a value is needed")
            out[name] = spec.default
            continue
        try:
            out[name] = _coerce(spec, value, workspace)
        except GeniiError as exc:
            problems.append(f"{spec.label or name}: {exc.message}")
    if problems:
        raise ValidationFailed("; ".join(problems), problems=problems)
    return out


def _coerce(spec: InputSpec, value: Any, workspace: Any) -> Any:
    kind = spec.type
    if kind == "number":
        n = value if isinstance(value, int | float) and not isinstance(value, bool) else parse_number(str(value))
        if n is None:
            raise ValidationFailed(f"'{value}' is not a number")
        return float(n)
    if kind == "boolean":
        if str(value).lower() not in ("true", "false", "yes", "no", "1", "0"):
            raise ValidationFailed(f"'{value}' is not yes or no")
        return str(value).lower() in ("true", "yes", "1")
    if kind == "date":
        d = value if isinstance(value, date) else parse_date(str(value))
        if d is None:
            raise ValidationFailed(f"'{value}' is not a date")
        return (d if isinstance(d, date) else d.value).isoformat()
    if kind in ("file", "folder"):
        path = workspace.resolve(str(value))
        if path.is_dir() != (kind == "folder"):
            raise ValidationFailed(f"'{value}' is not a {kind}")
        return workspace.relative(path)
    if kind == "files":
        items = value if isinstance(value, list) else [value]
        return [workspace.relative(workspace.resolve(str(v))) for v in items]
    if kind == "list" and not isinstance(value, list):
        return [v.strip() for v in str(value).split(",") if v.strip()]
    if kind == "object" and not isinstance(value, dict):
        raise ValidationFailed("a record is expected")
    return value

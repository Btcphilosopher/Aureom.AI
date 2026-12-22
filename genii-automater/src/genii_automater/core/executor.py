"""Runs one step: validate, authorise, ask, record intent, act, verify, record the result.

The order matters. Nothing with an external effect happens before the approval for that exact payload
has been found and the intent has been written to the commit ledger.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import select, update

from ..approvals.policies import Verdict, evaluate, payload_hash
from ..security.audit import canonical
from ..security.permissions import Level, Operation
from ..security.secrets import redact
from ..storage.models import Approval, CommitLedger, StepRecord, utcnow
from ..workflows.definition import NodeSpec, resolve
from ..workflows.nodes.base import NeedInput, Node, NodeResult, StepContext, get_node
from .errors import (
    DuplicateOperation,
    GeniiError,
    HumanInterventionRequired,
    OutcomeUnknown,
    PermissionDenied,
    StepTimeout,
    TransientError,
    ValidationFailed,
    VerificationFailed,
)
from .state import StepState
from .task import StepRejected, Suspended

if TYPE_CHECKING:
    from .runtime import Runtime


@dataclass
class Outcome:
    output: dict[str, Any]
    port: str = "default"


def _short(value: Any, limit: int = 1500) -> Any:
    """Keep records readable: long text and long lists are cut, and say so."""
    if isinstance(value, str) and len(value) > limit:
        return f"{value[:limit]}... ({len(value)} characters)"
    if isinstance(value, dict):
        return {k: _short(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_short(v, limit) for v in value[:50]] + ([f"... {len(value) - 50} more"] if len(value) > 50 else [])
    return value


class StepExecutor:
    def __init__(self, runtime: Runtime) -> None:
        self.rt = runtime

    # --- records ---

    def record(self, execution_id: str, key: str) -> StepRecord | None:
        with self.rt.db.session() as s:
            return s.scalar(
                select(StepRecord).where(StepRecord.execution_id == execution_id, StepRecord.step_key == key)
            )

    def save(self, execution_id: str, key: str, spec: NodeSpec, **values: Any) -> None:
        with self.rt.db.session() as s:
            row = s.scalar(
                select(StepRecord).where(StepRecord.execution_id == execution_id, StepRecord.step_key == key)
            )
            if row is None:
                node = get_node(spec.type)
                row = StepRecord(
                    execution_id=execution_id, step_key=key, node_id=spec.id, node_type=spec.type, name=spec.name or node.title,
                    application=node.application, level=int(node.level),
                )  # fmt: skip
                s.add(row)
            for name, value in values.items():
                setattr(row, name, value)

    async def _announce(self, ctx: StepContext, spec: NodeSpec, state: str, **extra: Any) -> None:
        await self.rt.events.publish(
            ctx.org_id,
            {"type": "step", "execution_id": ctx.execution_id, "step_key": ctx.step_key, "node_id": spec.id,
             "name": spec.name, "state": state, **extra},
        )  # fmt: skip

    # --- running ---

    async def execute(self, spec: NodeSpec, scope: dict[str, Any], ctx: StepContext) -> Outcome:
        """Run a step to completion, or raise. A step that already completed returns its stored result."""
        existing = self.record(ctx.execution_id, ctx.step_key)
        if existing and existing.state == StepState.COMPLETED:
            return Outcome(existing.output or {}, existing.port)
        node = get_node(spec.type)
        started = time.monotonic()

        async def progress(message: str) -> None:
            self.save(ctx.execution_id, ctx.step_key, spec, progress=message[:500])
            await self._announce(ctx, spec, "running", progress=message)

        ctx.progress, ctx.scope = progress, scope
        try:
            params = self._params(node, spec, scope)
            shown = _short(redact(params.model_dump(mode="json")))
            op = node.operation(params, ctx)
            self.save(
                ctx.execution_id, ctx.step_key, spec, state=StepState.RUNNING, params=shown, level=int(op.level), application=op.application,
                started_at=(existing.started_at if existing else None) or utcnow(), error=None, progress=None,
            )  # fmt: skip
            await self._announce(ctx, spec, "running", application=op.application, level=int(op.level))
            result = await self._authorised(node, spec, params, op, ctx)
        except Suspended as exc:
            self.save(ctx.execution_id, ctx.step_key, spec, state=StepState.WAITING, progress=f"waiting for {exc.kind}")
            await self._announce(ctx, spec, "waiting", waiting_for=exc.kind, approval_id=exc.approval_id)
            raise
        except asyncio.CancelledError:
            self.save(
                ctx.execution_id, ctx.step_key, spec, state=StepState.PENDING, progress="stopped before it finished"
            )
            raise
        except GeniiError as exc:
            await self._failed(ctx, spec, exc, time.monotonic() - started)
            raise
        except Exception as exc:  # a defect in a node must still leave an accurate record
            wrapped = GeniiError(f"unexpected {type(exc).__name__}: {exc}")
            await self._failed(ctx, spec, wrapped, time.monotonic() - started)
            raise wrapped from exc
        return result

    @staticmethod
    def _params(node: Node[Any], spec: NodeSpec, scope: dict[str, Any]) -> Any:
        try:
            ready = {k: v if k in node.deferred else resolve(v, scope) for k, v in spec.params.items()}
            return node.params.model_validate(ready)
        except ValidationError as exc:
            problems = [f"{'.'.join(map(str, e['loc'])) or 'settings'}: {e['msg']}" for e in exc.errors()]
            raise ValidationFailed("the step's settings are not valid: " + "; ".join(problems)) from exc

    async def _failed(self, ctx: StepContext, spec: NodeSpec, exc: GeniiError, seconds: float) -> None:
        state = StepState.REJECTED if isinstance(exc, StepRejected) else StepState.FAILED
        error = {"code": exc.code, "message": exc.message, "detail": json.loads(canonical(redact(exc.detail)))}
        self.save(
            ctx.execution_id,
            ctx.step_key,
            spec,
            state=state,
            error=error,
            finished_at=utcnow(),
            duration=round(seconds, 3),
        )
        self.rt.audit.record(
            ctx.org_id,
            "genii",
            f"step.{state}",
            execution_id=ctx.execution_id,
            step_key=ctx.step_key,
            type=spec.type,
            error=error,
        )
        await self._announce(ctx, spec, state, error=exc.message)

    async def _authorised(
        self, node: Node[Any], spec: NodeSpec, params: Any, op: Operation, ctx: StepContext
    ) -> Outcome:
        decision = evaluate(ctx.identity, op, self.rt.settings)
        if decision.verdict == Verdict.DENY:
            raise PermissionDenied(decision.reason, operation=op.name, level=int(op.level))
        if ctx.test_mode and (op.level >= Level.MODIFY or spec.type == "approval"):
            return await self._simulate(node, spec, params, op, ctx)
        self._load_answers(ctx)
        approval: Approval | None = None
        digest = ""
        if decision.verdict == Verdict.APPROVAL:
            digest = payload_hash(
                op, params.model_dump(mode="json"), await asyncio.to_thread(node.digests, params, ctx)
            )
            approval = await self._approval(node, spec, params, op, ctx, digest, decision.reason)
            ctx.approval_response = approval.response or {}
        self.rt.audit.record(
            ctx.org_id, ctx.identity.user_id, "step.started", execution_id=ctx.execution_id, step_key=ctx.step_key, level=int(op.level),
            operation=op.name, application=op.application, params=_short(params.model_dump(mode="json"), 300),
            approval_id=approval.id if approval else None, approved_by=approval.decided_by if approval else None,
        )  # fmt: skip
        started = time.monotonic()
        if op.idempotent:
            result, attempts = await self._attempts(node, spec, params, ctx)
        else:
            result, attempts = await self._commit(node, spec, params, op, ctx, digest)
        checks = await node.verify(params, result, ctx)
        verification = {"ok": all(c.ok for c in checks), "checks": [{"description": c.description, "ok": c.ok, "detail": c.detail} for c in checks]}  # fmt: skip
        if not verification["ok"]:
            self.save(ctx.execution_id, ctx.step_key, spec, verification=json.loads(canonical(verification)))
            failed = "; ".join(c.description for c in checks if not c.ok)
            raise VerificationFailed(
                f"the step ran but this did not check out: {failed}", checks=verification["checks"]
            )
        output = json.loads(canonical(result.output))
        self.save(
            ctx.execution_id, ctx.step_key, spec, state=StepState.COMPLETED, output=output, port=result.port, undo=result.undo,
            verification=json.loads(canonical(verification)), attempts=attempts, finished_at=utcnow(),
            duration=round(time.monotonic() - started, 3), error=None, progress=None,
        )  # fmt: skip
        self.rt.audit.record(
            ctx.org_id, "genii", "step.completed", execution_id=ctx.execution_id, step_key=ctx.step_key, level=int(op.level),
            operation=op.name, checks=len(checks), result=_short(output, 200),
        )  # fmt: skip
        await self._announce(ctx, spec, "completed", port=result.port, seconds=round(time.monotonic() - started, 2))
        return Outcome(output, result.port)

    async def _simulate(self, node: Node[Any], spec: NodeSpec, params: Any, op: Operation, ctx: StepContext) -> Outcome:
        """In test mode, steps that would change anything only show what they would do."""
        preview = json.loads(canonical(redact(await node.preview(params, ctx))))
        # Later steps can still refer to this one; the placeholder makes clear that nothing happened.
        output = {
            **dict.fromkeys(node.outputs, "[simulated]"),
            "simulated": True,
            "would_do": op.description,
            "preview": preview,
        }
        port = "approved" if spec.type == "approval" else "default"
        self.save(
            ctx.execution_id,
            ctx.step_key,
            spec,
            state=StepState.COMPLETED,
            output=output,
            port=port,
            finished_at=utcnow(),
            duration=0.0,
        )
        await self._announce(ctx, spec, "completed", simulated=True)
        return Outcome(output, port)

    # --- asking people ---

    def _load_answers(self, ctx: StepContext) -> None:
        answered = self.rt.approvals.latest(ctx.execution_id, ctx.step_key, "input", "input")
        if answered and answered.state == "answered":
            ctx.answers = {**(answered.preview.get("so_far") or {}), **(answered.response or {})}

    async def _approval(
        self, node: Node[Any], spec: NodeSpec, params: Any, op: Operation, ctx: StepContext, digest: str, why: str
    ) -> Approval:  # fmt: skip
        if granted := self.rt.approvals.grant(ctx.execution_id, ctx.step_key, digest):
            return granted
        last = self.rt.approvals.latest(ctx.execution_id, ctx.step_key, "approval")
        changed = bool(last and last.state == "approved")
        if last and last.grants.get(ctx.step_key) == digest:
            if last.state == "pending":
                raise Suspended("approval", last.id)
            if last.state == "rejected":
                raise StepRejected(f"rejected by {last.decided_by}: {last.reason}", approval_id=last.id)
        preview = await node.preview(params, ctx)
        if changed:
            preview["changed_since_approval"] = (
                "What would be done is different from what was approved, so it must be approved again."
            )
        body = {
            "summary": op.description or node.title,
            "why": why,
            "application": op.application,
            "reversible": op.reversible,
            **preview,
        }
        approval_id = self.rt.approvals.request(
            org_id=ctx.org_id, execution_id=ctx.execution_id, step_key=ctx.step_key, kind="approval", operation=op.name, level=int(op.level),
            title=spec.name or node.title, preview=json.loads(canonical(body)), grants={ctx.step_key: digest}, requested_by=ctx.identity.user_id,
        )  # fmt: skip
        await self.rt.announce_request(ctx, approval_id, spec.name or node.title, "approval")
        raise Suspended("approval", approval_id)

    async def _ask(self, ctx: StepContext, title: str, operation: str, preview: dict[str, Any]) -> None:
        last = self.rt.approvals.latest(ctx.execution_id, ctx.step_key, "input", operation)
        if last and last.state == "pending":
            raise Suspended("input", last.id)
        if last and last.state == "rejected":
            raise StepRejected(f"{last.decided_by} chose not to continue: {last.reason}", approval_id=last.id)
        approval_id = self.rt.approvals.request(
            org_id=ctx.org_id, execution_id=ctx.execution_id, step_key=ctx.step_key, kind="input", operation=operation, level=1, title=title,
            preview=json.loads(canonical(preview)), grants={}, requested_by=ctx.identity.user_id,
        )  # fmt: skip
        await self.rt.announce_request(ctx, approval_id, title, "input")
        raise Suspended("input", approval_id)

    # --- acting ---

    async def _once(self, node: Node[Any], spec: NodeSpec, params: Any, ctx: StepContext) -> NodeResult:
        limit = spec.timeout or node.timeout or self.rt.settings.default_step_timeout
        try:
            async with asyncio.timeout(limit):
                return await node.run(params, ctx)
        except TimeoutError as exc:
            raise StepTimeout(f"the step took longer than {limit:g} seconds") from exc
        except NeedInput as need:
            await self._ask(ctx, need.title, "input", {"fields": need.fields, "so_far": ctx.answers, **need.context})
            raise AssertionError from need  # _ask always raises
        except HumanInterventionRequired as exc:
            await self._ask(ctx, exc.message, "intervention", {"message": exc.message, "fields": [], **exc.detail})
            raise AssertionError from exc

    async def _attempts(self, node: Node[Any], spec: NodeSpec, params: Any, ctx: StepContext) -> tuple[NodeResult, int]:
        delay = spec.retry.delay
        for attempt in range(1, spec.retry.attempts + 1):
            try:
                return await self._once(node, spec, params, ctx), attempt
            except TransientError as exc:
                self.save(ctx.execution_id, ctx.step_key, spec, attempts=attempt)
                if attempt == spec.retry.attempts:
                    raise
                self.rt.audit.record(
                    ctx.org_id,
                    "genii",
                    "step.retry",
                    execution_id=ctx.execution_id,
                    step_key=ctx.step_key,
                    attempt=attempt,
                    error=exc.message,
                )
                await ctx.progress(f"attempt {attempt} failed ({exc.message}); trying again in {delay:g} s")
                await asyncio.sleep(delay)
                delay *= spec.retry.backoff
        raise AssertionError("unreachable")

    async def _commit(
        self, node: Node[Any], spec: NodeSpec, params: Any, op: Operation, ctx: StepContext, digest: str
    ) -> tuple[NodeResult, int]:  # fmt: skip
        """At most once. The intent is written before the act, so a crash in between is noticed and never repeated blindly."""
        key = node.commit_key(params, ctx) or f"{ctx.execution_id}:{ctx.step_key}:{digest or payload_hash(op, params.model_dump(mode='json'), {})}"  # fmt: skip
        key = f"{op.name}:{key}"[:300]
        stored = await self._claim(key, op, ctx)
        if stored is not None:
            return NodeResult(
                output=stored.get("output", {}), port=stored.get("port", "default"), undo=stored.get("undo")
            ), 1
        delay, attempt = spec.retry.delay, 0
        while True:
            attempt += 1
            work = asyncio.ensure_future(node.run(params, ctx))
            try:
                limit = spec.timeout or node.timeout or self.rt.settings.default_step_timeout
                async with asyncio.timeout(limit):
                    # Shielded: pausing or cancelling a run must not cut an external act in half.
                    result = await asyncio.shield(work)
            except asyncio.CancelledError:
                await asyncio.wait({work}, timeout=60)
                self._settle_cancelled(key, ctx, work)
                raise
            except TimeoutError:
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await work
                await self._resolve_unknown(
                    key,
                    ctx,
                    OutcomeUnknown("the step did not finish in time, so it is not known whether it took effect"),
                )
            except OutcomeUnknown as exc:
                await self._resolve_unknown(key, ctx, exc)
            except TransientError as exc:  # raised only for failures before any effect
                if attempt >= spec.retry.attempts:
                    self._mark(key, ctx, "failed", {"error": exc.message})
                    raise
                await ctx.progress(f"attempt {attempt} failed ({exc.message}); trying again in {delay:g} s")
                await asyncio.sleep(delay)
                delay *= spec.retry.backoff
                continue
            except NeedInput as need:
                self._mark(key, ctx, "failed", {"error": "waiting for input"})
                await self._ask(
                    ctx, need.title, "input", {"fields": need.fields, "so_far": ctx.answers, **need.context}
                )
            except HumanInterventionRequired as exc:
                self._mark(key, ctx, "failed", {"error": exc.message})
                await self._ask(ctx, exc.message, "intervention", {"message": exc.message, "fields": [], **exc.detail})
            except GeniiError as exc:
                self._mark(key, ctx, "failed", {"error": exc.message})
                raise
            except Exception as exc:
                await self._resolve_unknown(
                    key, ctx, OutcomeUnknown(f"the step stopped unexpectedly ({type(exc).__name__}: {exc})")
                )
            else:
                self._mark(key, ctx, "done", {"output": result.output, "port": result.port, "undo": result.undo})
                return result, attempt

    async def _claim(self, key: str, op: Operation, ctx: StepContext) -> dict[str, Any] | None:
        """Write the intent. Returns the stored result when this very step already did it."""
        with self.rt.db.session() as s:
            row = s.scalar(
                select(CommitLedger).where(CommitLedger.org_id == ctx.org_id, CommitLedger.key == key).with_for_update()
            )
            if row is None:
                s.add(CommitLedger(org_id=ctx.org_id, key=key, operation=op.name, execution_id=ctx.execution_id, step_key=ctx.step_key, state="started"))  # fmt: skip
                return None
            ours = row.execution_id == ctx.execution_id and row.step_key == ctx.step_key
            if row.state == "failed":
                row.state, row.execution_id, row.step_key, row.result = "started", ctx.execution_id, ctx.step_key, None
                return None
            if row.state == "done":
                if ours:
                    return row.result or {}
                raise DuplicateOperation(
                    f"this was already done on {row.updated_at:%d %B %Y at %H:%M} by another run", execution_id=row.execution_id, result=_short(row.result)
                )  # fmt: skip
            if not ours:
                raise DuplicateOperation(
                    "another run is doing this, or stopped while doing it", execution_id=row.execution_id
                )
        await self._resolve_unknown(key, ctx, OutcomeUnknown("the run stopped while this step was in progress"))
        return await self._claim(key, op, ctx)

    async def _resolve_unknown(self, key: str, ctx: StepContext, exc: OutcomeUnknown) -> None:
        """Ask a person what really happened. Returns once an unused answer has been recorded in the ledger."""
        last = self.rt.approvals.latest(ctx.execution_id, ctx.step_key, "input", "outcome")
        if (
            last
            and last.state == "answered"
            and (last.response or {}).get("outcome")
            and last.preview.get("ledger") == key
        ):
            with self.rt.db.session() as s:  # an answer settles one attempt, not the next one as well
                s.execute(update(Approval).where(Approval.id == last.id).values(state="used"))
            happened = (last.response or {})["outcome"] == "done"
            self._mark(
                key,
                ctx,
                "done" if happened else "failed",
                {"output": {"confirmed_by": last.decided_by, "note": (last.response or {}).get("note", "")}},
            )
            return
        await self._ask(
            ctx, "Check whether this took effect", "outcome",
            {"message": f"{exc.message}. It will not be repeated until you say what happened.", "ledger": key, "attempt": utcnow().isoformat(),
             "fields": [
                 {"name": "outcome", "label": "What did you find?", "type": "select", "required": True,
                  "options": [{"value": "done", "label": "It was completed"}, {"value": "not_done", "label": "It did not happen"}]},
                 {"name": "note", "label": "Reference or note", "type": "text", "required": False}],
             **exc.detail},
        )  # fmt: skip

    def _mark(self, key: str, ctx: StepContext, state: str, result: dict[str, Any]) -> None:
        with self.rt.db.session() as s:
            row = s.scalar(select(CommitLedger).where(CommitLedger.org_id == ctx.org_id, CommitLedger.key == key))
            assert row is not None
            row.state, row.result = state, json.loads(canonical(result))

    def _settle_cancelled(self, key: str, ctx: StepContext, work: asyncio.Future[NodeResult]) -> None:
        """The run was stopped while the act was under way: record how the act itself ended."""
        if not work.done() or work.cancelled():
            return  # stays 'started': the next run asks a person
        exc = work.exception()
        if exc is None:
            r = work.result()
            self._mark(key, ctx, "done", {"output": r.output, "port": r.port, "undo": r.undo})
        elif isinstance(exc, GeniiError) and not isinstance(exc, OutcomeUnknown):
            self._mark(key, ctx, "failed", {"error": exc.message})

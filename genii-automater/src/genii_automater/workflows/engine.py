"""Drives an execution through its graph.

A run can stop at any moment and be picked up again: the engine walks the graph from the start, and
steps that already completed return their stored results. Waiting for a person, pausing, a crash and a
restart are therefore all the same thing to it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import func, select

from ..core.errors import GeniiError, ValidationFailed
from ..core.executor import StepExecutor
from ..core.state import ExecutionState, StepState, check_transition
from ..core.task import StepRejected, Suspended
from ..security.audit import canonical
from ..security.permissions import Identity
from ..storage.models import Approval, Execution, StepRecord, User, utcnow
from .definition import Graph, NodeSpec, WorkflowDefinition, lookup, references, resolve, test
from .nodes.base import StepContext

if TYPE_CHECKING:
    from ..core.runtime import Runtime

SKIPPED = object()


class _Stop(Exception):
    """Paused, cancelled or lease lost."""


class Engine:
    def __init__(self, runtime: Runtime) -> None:
        self.rt = runtime
        self.steps = StepExecutor(runtime)
        self.active: dict[str, _Run] = {}

    async def run(self, execution_id: str) -> ExecutionState:
        """Advance an execution as far as it can go now. Safe to call twice: only one caller gets the lease."""
        owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        claimed = self._claim(execution_id, owner)
        if isinstance(claimed, ExecutionState):
            return claimed
        run = _Run(self, claimed, owner)
        self.active[execution_id] = run
        try:
            return await run.drive()
        finally:
            self.active.pop(execution_id, None)

    def _claim(self, execution_id: str, owner: str) -> Execution | ExecutionState:
        now = utcnow()
        with self.rt.db.session() as s:
            ex = s.scalar(select(Execution).where(Execution.id == execution_id).with_for_update())
            if ex is None:
                raise ValidationFailed("no such execution")
            state = ExecutionState(ex.state)
            abandoned = state == ExecutionState.RUNNING and (ex.lease_expires_at is None or ex.lease_expires_at < now)
            if state not in (ExecutionState.PENDING, ExecutionState.INTERRUPTED) and not abandoned:
                return state
            if ex.control == "cancel":
                ex.state, ex.control, ex.finished_at = ExecutionState.CANCELLED, None, now
                return ExecutionState.CANCELLED
            if ex.control == "pause":
                ex.state, ex.control = ExecutionState.PAUSED, None
                return ExecutionState.PAUSED
            ex.state, ex.lease_owner = ExecutionState.RUNNING, owner
            ex.lease_expires_at = now + timedelta(seconds=self.rt.settings.lease_seconds)
            ex.started_at = ex.started_at or now
            self.rt.audit.record(ex.org_id, "genii", "execution.resumed" if abandoned or state == ExecutionState.INTERRUPTED else "execution.running", execution_id=ex.id, session=s)  # fmt: skip
            s.flush()
            s.expunge(ex)
            return ex


class _Run:
    def __init__(self, engine: Engine, execution: Execution, owner: str) -> None:
        self.engine, self.rt, self.ex, self.owner = engine, engine.rt, execution, owner
        self.definition = WorkflowDefinition.model_validate(execution.definition)
        self.slots = asyncio.Semaphore(min(self.definition.concurrency, self.rt.settings.max_parallel_steps))
        self.stopping: str | None = None
        self.tasks: set[asyncio.Task[Any]] = set()
        self.identity = self._identity()
        self.workspace = self.rt.workspace(execution.org_id, execution.project_id)
        self.started = asyncio.get_running_loop().time()

    def _identity(self) -> Identity:
        """Whose permissions apply. Looked up now, so a revoked account cannot keep working through old runs."""
        with self.rt.db.session() as s:
            user = s.get(User, self.ex.run_as)
            if user is None or user.disabled or user.org_id != self.ex.org_id:
                raise ValidationFailed("the account this run belongs to is disabled or no longer exists")
            return Identity.for_role(
                user.id, user.org_id, user.role, user.name, user.email, limit=self.ex.inputs.get("_scopes")
            )

    # --- life cycle ---

    async def drive(self) -> ExecutionState:
        heartbeat = asyncio.create_task(self._heartbeat())
        await self._publish(ExecutionState.RUNNING)
        try:
            while True:
                state, values = await self._attempt()
                if state.waiting:
                    if (parked := self._park(state)) is None:
                        continue  # a decision arrived while other steps were still running
                    return await self._published(parked)
                return await self._published(self._finish(state, values))
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _attempt(self) -> tuple[ExecutionState, dict[str, Any]]:
        scope = self._scope()
        left = self.definition.timeout - self.ex.active_seconds
        try:
            async with asyncio.timeout(max(left, 1)):
                outputs = await self._graph(self.definition, scope, "")
        except TimeoutError:
            return ExecutionState.FAILED, {"error": {"code": "timeout", "message": f"the workflow used up its {self.definition.timeout:g} seconds of working time"}}  # fmt: skip
        except Suspended as exc:
            return (ExecutionState.WAITING_APPROVAL if exc.kind == "approval" else ExecutionState.WAITING_INPUT), {}
        except _Stop:
            return (ExecutionState.CANCELLED if self.stopping == "cancel" else ExecutionState.PAUSED), {}
        except StepRejected as exc:
            return ExecutionState.REJECTED, {"error": {"code": exc.code, "message": exc.message}}
        except GeniiError as exc:
            return ExecutionState.FAILED, {"error": {"code": exc.code, "message": exc.message, "detail": json.loads(canonical(exc.detail))}}  # fmt: skip
        return self._complete({**scope, "steps": outputs})

    def _scope(self) -> dict[str, Any]:
        now = utcnow()
        outdir = self.workspace.run_dir(self.ex.id)
        return {
            "inputs": self.ex.inputs, "steps": {}, "trigger": self.ex.inputs.get("_trigger") or {},
            "today": (self.ex.started_at or now).date().isoformat(), "now": now.isoformat(timespec="seconds"),
            "execution": {"id": self.ex.id, "output_dir": self.workspace.relative(outdir), "started_at": (self.ex.started_at or now).isoformat()},
        }  # fmt: skip

    def _complete(self, scope: dict[str, Any]) -> tuple[ExecutionState, dict[str, Any]]:
        """A run is complete only when its completion checks hold."""
        checks = []
        for c in self.definition.completion:
            try:
                ok, left, right = test(c.check, scope)
                checks.append({"description": c.description, "ok": ok, "found": left, "expected": right})
            except GeniiError as exc:
                checks.append({"description": c.description, "ok": False, "found": exc.message})
        try:
            outputs = resolve(self.definition.outputs, scope)
        except GeniiError as exc:
            outputs = {}
            checks.append({"description": "every declared output has a value", "ok": False, "found": exc.message})
        completion = json.loads(canonical({"ok": all(c["ok"] for c in checks), "checks": checks}))
        values: dict[str, Any] = {"outputs": json.loads(canonical(outputs)), "completion": completion}
        if self.ex.test_mode or completion["ok"]:
            return ExecutionState.COMPLETED, values
        failed = "; ".join(c["description"] for c in checks if not c["ok"])
        values["error"] = {
            "code": "completion_not_met",
            "message": f"every step ran, but this could not be confirmed: {failed}",
        }
        return ExecutionState.FAILED, values

    def _park(self, state: ExecutionState) -> ExecutionState | None:
        """Enter a waiting state, unless what we are waiting for has been answered in the meantime."""
        with self.rt.db.session() as s:
            ex = s.scalar(select(Execution).where(Execution.id == self.ex.id).with_for_update())
            assert ex is not None
            waiting = s.scalars(select(StepRecord.step_key).where(StepRecord.execution_id == ex.id, StepRecord.state == StepState.WAITING)).all()  # fmt: skip
            open_for = s.scalars(
                select(Approval.step_key).where(Approval.execution_id == ex.id, Approval.state == "pending")
            ).all()
            if set(waiting) - set(open_for) and ex.lease_owner == self.owner:
                return None
            return self._write(s, ex, state, {})

    def _finish(self, state: ExecutionState, values: dict[str, Any]) -> ExecutionState:
        with self.rt.db.session() as s:
            ex = s.scalar(select(Execution).where(Execution.id == self.ex.id).with_for_update())
            assert ex is not None
            return self._write(s, ex, state, values)

    def _write(self, s: Any, ex: Execution, state: ExecutionState, values: dict[str, Any]) -> ExecutionState:
        if ex.lease_owner != self.owner:
            return ExecutionState(ex.state)  # another worker took over; its record is the true one
        ex.active_seconds = round(self.ex.active_seconds + self._elapsed(), 3)
        ex.state, ex.lease_owner, ex.lease_expires_at, ex.control = check_transition(ex.state, state), None, None, None
        ex.error = values.get("error")
        ex.outputs, ex.completion = values.get("outputs", ex.outputs), values.get("completion", ex.completion)
        if state.terminal:
            ex.finished_at = utcnow()
        ex.output_dir = self.workspace.relative(self.workspace.run_dir(ex.id))
        if state in (ExecutionState.CANCELLED, ExecutionState.REJECTED, ExecutionState.FAILED):
            for a in s.scalars(select(Approval).where(Approval.execution_id == ex.id, Approval.state == "pending")):
                a.state = "withdrawn"
        self.rt.audit.record(
            ex.org_id,
            "genii",
            f"execution.{state}",
            execution_id=ex.id,
            session=s,
            error=ex.error,
            completion=ex.completion,
        )
        return state

    async def _published(self, state: ExecutionState) -> ExecutionState:
        await self._publish(state)
        if state.terminal:
            await self.rt.on_finished(self.ex.org_id, self.ex.id, state)
        return state

    async def _publish(self, state: ExecutionState) -> None:
        await self.rt.events.publish(self.ex.org_id, {"type": "execution", "execution_id": self.ex.id, "automation_id": self.ex.automation_id, "state": state})  # fmt: skip

    def _elapsed(self) -> float:
        return asyncio.get_running_loop().time() - self.started

    async def _heartbeat(self) -> None:
        """Keep the lease, and notice pause and cancel requests."""
        lease = self.rt.settings.lease_seconds
        renewed = asyncio.get_running_loop().time()
        while True:
            await asyncio.sleep(0.5)
            now = asyncio.get_running_loop().time()
            renew = now - renewed > lease / 3
            with contextlib.suppress(Exception), self.rt.db.session() as s:
                row = s.execute(
                    select(Execution.control, Execution.lease_owner).where(Execution.id == self.ex.id)
                ).one()
                if row.lease_owner != self.owner:
                    self.stop("lost")
                    return
                if row.control:
                    self.stop(row.control)
                if renew:
                    ex = s.get_one(Execution, self.ex.id)
                    ex.lease_expires_at = utcnow() + timedelta(seconds=lease)
                    renewed = now
            if now - renewed > lease:  # the database has been unreachable for a whole lease; someone else may take over
                self.stop("lost")
                return

    def stop(self, how: str) -> None:
        if self.stopping == how:
            return
        self.stopping = how
        if how in ("cancel", "lost"):
            for task in list(self.tasks):
                task.cancel()

    # --- graph ---

    async def _graph(self, graph: Graph, scope: dict[str, Any], prefix: str) -> dict[str, Any]:
        """Run every step whose predecessors have finished. Returns outputs by step id."""
        incoming: dict[str, list[tuple[str, str]]] = {n.id: [] for n in graph.nodes}
        for e in graph.edges:
            incoming[e.target].append((e.source, e.port))
        results: dict[str, Any] = {}  # step id -> (port, output) or SKIPPED
        outputs: dict[str, Any] = {}
        outer = scope["steps"]
        waiting: list[Suspended] = []
        parked: set[str] = set()
        failure: GeniiError | None = None
        running: dict[asyncio.Task[Any], NodeSpec] = {}
        remaining = {n.id: n for n in graph.nodes}

        def advance() -> None:
            changed = True
            while changed:
                changed = False
                for n in list(remaining.values()):
                    sources = incoming[n.id]
                    if any(src not in results for src, _ in sources):
                        continue
                    del remaining[n.id]
                    changed = True
                    live = not sources or any(
                        results[src] is not SKIPPED and results[src][0] == port for src, port in sources
                    )
                    if not live:
                        results[n.id] = SKIPPED
                        self._skip(n, prefix)
                        continue
                    inner = {**scope, "steps": {**outer, **outputs}}
                    task = asyncio.create_task(self._step(n, inner, prefix, graph))
                    self.tasks.add(task)
                    task.add_done_callback(self.tasks.discard)
                    running[task] = n

        while True:
            if not self.stopping and failure is None:
                advance()
            if not running:
                break
            done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                spec = running.pop(task)
                try:
                    port, output = task.result()
                    results[spec.id], outputs[spec.id] = (port, output), output
                except Suspended as exc:
                    waiting.append(exc)
                    parked.add(spec.id)
                except asyncio.CancelledError:
                    if not self.stopping:
                        raise
                except _Stop:
                    pass
                except GeniiError as exc:
                    failure = self._handle(spec, exc, results, outputs) or failure
        if self.stopping:
            raise _Stop
        if failure:
            raise failure
        if waiting:
            # Approvals first: they are what most often holds up a run.
            raise next((w for w in waiting if w.kind == "input"), waiting[0])
        return {**outer, **outputs}

    @staticmethod
    def _handle(spec: NodeSpec, exc: GeniiError, results: dict[str, Any], outputs: dict[str, Any]) -> GeniiError | None:
        error = {"error": {"code": exc.code, "message": exc.message}}
        if isinstance(exc, StepRejected) and spec.on_error != "route":
            return exc
        if spec.on_error == "continue":
            results[spec.id], outputs[spec.id] = ("default", error), error
            return None
        if spec.on_error == "route":
            results[spec.id], outputs[spec.id] = ("error", error), error
            return None
        exc.detail.setdefault("step", spec.id)
        return exc

    def _skip(self, spec: NodeSpec, prefix: str) -> None:
        key = f"{prefix}{spec.id}"
        if self.engine.steps.record(self.ex.id, key) is None:
            self.engine.steps.save(self.ex.id, key, spec, state=StepState.SKIPPED)

    async def _step(
        self, spec: NodeSpec, scope: dict[str, Any], prefix: str, graph: Graph
    ) -> tuple[str, dict[str, Any]]:
        key = f"{prefix}{spec.id}"
        if spec.type == "loop":
            return await self._loop(spec, scope, key)
        async with self.slots:
            if self.stopping:
                raise _Stop
            outcome = await self.engine.steps.execute(spec, scope, self._context(key, scope, graph, prefix))
            return outcome.port, outcome.output

    def _context(self, key: str, scope: dict[str, Any], graph: Graph, prefix: str) -> StepContext:
        return StepContext(
            runtime=self.rt, identity=self.identity, project_id=self.ex.project_id, execution_id=self.ex.id, step_key=key,
            workspace=self.workspace, outdir=self.workspace.run_dir(self.ex.id), test_mode=self.ex.test_mode, scope=scope, graph=graph, prefix=prefix,
        )  # fmt: skip

    async def _loop(self, spec: NodeSpec, scope: dict[str, Any], key: str) -> tuple[str, dict[str, Any]]:
        from .nodes.control import LoopParams

        done = self.engine.steps.record(self.ex.id, key)
        if done and done.state == StepState.COMPLETED:
            return done.port, done.output or {}
        try:
            p = LoopParams.model_validate(
                {**spec.params, "items": resolve(spec.params.get("items"), scope), "collect": None}
            )
        except (ValidationError, GeniiError) as exc:
            message = exc.message if isinstance(exc, GeniiError) else "; ".join(str(e["msg"]) for e in exc.errors())
            raise ValidationFailed(f"the loop cannot start: {message}") from exc
        if len(p.items) > p.max_items:
            raise ValidationFailed(f"the loop has {len(p.items)} items; the limit is {p.max_items}")
        self.engine.steps.save(self.ex.id, key, spec, state=StepState.RUNNING, started_at=(done.started_at if done else None) or utcnow(), progress=f"0 of {len(p.items)}")  # fmt: skip
        gate = asyncio.Semaphore(p.parallel)
        finished = 0
        body = spec.body
        assert body is not None

        async def one(i: int, item: Any) -> dict[str, Any]:
            nonlocal finished
            async with gate:
                if self.stopping:
                    raise _Stop
                inner = {**scope, "item": item, "index": i}
                steps = await self._graph(body, inner, f"{key}[{i}]/")  # type: ignore[arg-type]
                finished += 1
                self.engine.steps.save(self.ex.id, key, spec, progress=f"{finished} of {len(p.items)}")
                collect = spec.params.get("collect")
                value = (
                    resolve(collect, {**inner, "steps": steps})
                    if collect is not None
                    else {n.id: steps.get(n.id) for n in body.nodes}
                )  # type: ignore[union-attr]
                return {"ok": True, "result": value}

        outcomes = await asyncio.gather(*(one(i, item) for i, item in enumerate(p.items)), return_exceptions=True)
        errors, waiting, rows = [], [], []
        for i, o in enumerate(outcomes):
            if isinstance(o, Suspended):
                waiting.append(o)
            elif isinstance(o, GeniiError) and p.on_item_error == "continue":
                errors.append({"index": i, "item": p.items[i], "code": o.code, "message": o.message})
            elif isinstance(o, BaseException):
                if not isinstance(o, _Stop | asyncio.CancelledError):
                    self.engine.steps.save(self.ex.id, key, spec, state=StepState.FAILED, error={"message": str(o), "item": i}, finished_at=utcnow())  # fmt: skip
                raise o
            else:
                rows.append(o["result"])
        if waiting:
            self.engine.steps.save(
                self.ex.id, key, spec, state=StepState.RUNNING, progress=f"{len(waiting)} waiting for a person"
            )
            raise next((w for w in waiting if w.kind == "input"), waiting[0])
        output = json.loads(
            canonical(
                {
                    "results": rows,
                    "count": len(p.items),
                    "succeeded": len(rows),
                    "failed": len(errors),
                    "errors": errors,
                }
            )
        )
        self.engine.steps.save(
            self.ex.id, key, spec, state=StepState.COMPLETED, output=output, finished_at=utcnow(), progress=None
        )
        return "default", output


def step_counts(rt: Runtime, execution_id: str) -> dict[str, int]:
    with rt.db.session() as s:
        rows = s.execute(
            select(StepRecord.state, func.count())
            .where(StepRecord.execution_id == execution_id)
            .group_by(StepRecord.state)
        )
        return {state: n for state, n in rows}


__all__ = ["Engine", "lookup", "references", "step_counts"]

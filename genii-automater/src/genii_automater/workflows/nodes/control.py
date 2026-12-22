"""Blocks that steer a run: start, branch, repeat, ask, check, finish."""

from __future__ import annotations

import hashlib
import json
import shutil
from typing import Any, Literal

from pydantic import Field

from ...approvals.policies import payload_hash
from ...core.errors import GeniiError, ValidationFailed, VerificationFailed
from ...core.task import StepRejected, Suspended
from ...security.audit import canonical
from ...security.isolation import sha256_file, unique_path
from ...security.permissions import Level, Scope
from ...security.secrets import redact
from ..definition import Condition, ConditionGroup, NodeSpec, resolve, test, test_group
from .base import Check, NeedInput, Node, NodeResult, Params, StepContext, get_node, register


class Empty(Params):
    pass


@register
class Trigger(Node[Empty]):
    type, title, category = "trigger", "Trigger", "Start"
    description = "Marks where a run starts, whether by hand or by an event, and passes the event on"
    params = Empty
    outputs = {"event": "What started the run"}
    typical_seconds = 0

    async def run(self, p: Empty, ctx: StepContext) -> NodeResult:
        return NodeResult({"event": ctx.scope.get("trigger") or {}})


@register
class Schedule(Node[Empty]):
    type, title, category = "schedule", "Schedule", "Start"
    description = "Marks a run that starts at set times. The times are part of the workflow's settings"
    params = Empty
    outputs = {"date": "The date of this run"}
    typical_seconds = 0

    async def run(self, p: Empty, ctx: StepContext) -> NodeResult:
        return NodeResult({"date": ctx.scope.get("today")})


class ConditionParams(Params):
    when: ConditionGroup


@register
class Branch(Node[ConditionParams]):
    type, title, category = "condition", "Conditional branch", "Logic"
    description = "Follows 'true' when the conditions hold, otherwise 'false'"
    ports = ("true", "false")
    params = ConditionParams
    deferred = ("when",)
    outputs = {"result": "Whether the conditions held", "checks": "Each condition with the values compared"}
    typical_seconds = 0

    async def run(self, p: ConditionParams, ctx: StepContext) -> NodeResult:
        ok, checks = test_group(p.when, ctx.scope)
        return NodeResult({"result": ok, "checks": checks}, "true" if ok else "false")


class LoopParams(Params):
    items: list[Any] = Field(description="The list to go through")
    collect: Any = Field(None, description="What to keep from each round, such as {{ steps.read.text }}")
    parallel: int = Field(1, ge=1, le=8)
    max_items: int = Field(500, ge=1, le=5000)
    on_item_error: Literal["fail", "continue"] = "fail"


@register
class Loop(Node[LoopParams]):
    type, title, category = "loop", "Loop", "Logic"
    description = "Repeats the steps inside it for every item in a list, available there as {{ item }}"
    params = LoopParams
    outputs = {
        "results": "One entry per item",
        "count": "Items",
        "succeeded": "Items that worked",
        "failed": "Items that did not",
        "errors": "What went wrong",
    }
    typical_seconds = 5

    async def run(self, p: LoopParams, ctx: StepContext) -> NodeResult:
        raise ValidationFailed("loops are run by the engine")


class ApprovalParams(Params):
    title: str = "Approve"
    message: str = ""
    show: Any = Field(None, description="Values the approver should see")
    files: list[str] = Field(default_factory=list, description="Files the approver should open")
    covers: list[str] = Field(
        default_factory=list,
        description="Later steps this one decision approves, shown exactly as they will run. For a loop, every item",
    )


@register
class ApprovalNode(Node[ApprovalParams]):
    type, title, category = "approval", "Approval", "People"
    description = "Waits for a person to approve or reject. It can approve several later steps at once, each bound to its exact content"
    ports = ("approved", "rejected")
    params = ApprovalParams
    outputs = {"approved": "True or false", "by": "Who decided", "reason": "Their reason"}
    typical_seconds = 0

    async def preview(self, p: ApprovalParams, ctx: StepContext) -> dict[str, Any]:
        return {"message": p.message, "show": p.show, "files": p.files}

    async def run(self, p: ApprovalParams, ctx: StepContext) -> NodeResult:
        files = {ctx.rel(f): sha256_file(f) for f in ctx.paths(p.files)}
        own = hashlib.sha256(canonical([p.model_dump(mode="json"), files]).encode()).hexdigest()
        grants, steps, level = {ctx.step_key: own}, [], int(Level.PREPARE)
        attestations: list[dict[str, Any]] = []
        for name in p.covers:
            for key, digest, view, op_level in await self._covered(name, ctx):
                grants[key] = digest
                attestations += view.pop("attestations", None) or []
                steps.append(view)
                level = max(level, op_level)
        last = ctx.runtime.approvals.latest(ctx.execution_id, ctx.step_key, "approval")
        if last and last.grants == grants:
            if last.state == "pending":
                raise Suspended("approval", last.id)
            if last.state in ("approved", "rejected"):
                approved = last.state == "approved"
                routed = ctx.graph and any(
                    e.source == ctx.step_key.removeprefix(ctx.prefix) and e.port == "rejected" for e in ctx.graph.edges
                )
                if not approved and not routed:
                    raise StepRejected(f"rejected by {last.decided_by}: {last.reason}", approval_id=last.id)
                return NodeResult(
                    {"approved": approved, "by": last.decided_by, "reason": last.reason or ""}, last.state
                )
        preview = {
            "summary": p.message or p.title,
            "show": p.show,
            "files": list(files),
            "steps": _together(steps),
            "attestations": attestations,
        }
        approval_id = ctx.runtime.approvals.request(
            org_id=ctx.org_id, execution_id=ctx.execution_id, step_key=ctx.step_key, kind="approval", operation="approval", level=level,
            title=p.title, preview=_json(preview), grants=grants, requested_by=ctx.identity.user_id,
        )  # fmt: skip
        await ctx.runtime.announce_request(ctx, approval_id, p.title, "approval")
        raise Suspended("approval", approval_id)

    @staticmethod
    async def _covered(name: str, ctx: StepContext) -> list[tuple[str, str, dict[str, Any], int]]:
        """Each step the decision covers, exactly as it will run. For a loop, those of every item that change something."""
        spec = ctx.graph.node(name) if ctx.graph else None
        if spec is None:
            raise ValidationFailed(f"the approval covers '{name}', which does not exist")
        if spec.type != "loop":
            return [await ApprovalNode._exact(spec, ctx.scope, f"{ctx.prefix}{name}", ctx)]
        assert spec.body is not None
        items = resolve(spec.params.get("items"), ctx.scope)
        steps = [n for n in spec.body.nodes if get_node(n.type).level >= Level.MODIFY]
        return [
            await ApprovalNode._exact(
                n, {**ctx.scope, "item": item, "index": i}, f"{ctx.prefix}{name}[{i}]/{n.id}", ctx
            )
            for i, item in enumerate(items)
            for n in steps
        ]

    @staticmethod
    async def _exact(
        spec: NodeSpec, scope: dict[str, Any], key: str, ctx: StepContext
    ) -> tuple[str, str, dict[str, Any], int]:
        node = get_node(spec.type)
        try:
            params = node.params.model_validate(
                {k: v if k in node.deferred else resolve(v, scope) for k, v in spec.params.items()}
            )
        except GeniiError as exc:
            raise ValidationFailed(
                f"'{spec.name}' cannot be approved in advance because it depends on something not known yet: {exc.message}"
            ) from exc
        op = node.operation(params, ctx)
        digest = payload_hash(op, params.model_dump(mode="json"), node.digests(params, ctx))
        view = {
            "step": spec.id,
            "title": spec.name or node.title,
            "level": int(op.level),
            "application": op.application,
            **await node.preview(params, ctx),
        }
        return key, digest, view, int(op.level)


def _together(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same act for many items reads as one entry with a row for each item."""
    out: list[dict[str, Any]] = []
    rows: dict[str, list[Any]] = {}
    for view in steps:
        common = {k: v for k, v in view.items() if k != "values"}
        kind = canonical(common)
        if not isinstance(view.get("values"), dict):
            out.append(view)
        elif kind in rows:
            rows[kind].append(view["values"])
        else:
            rows[kind] = [view["values"]]
            out.append({**common, "values": rows[kind]})
    return [
        {**v, "values": v["values"][0]} if isinstance(v.get("values"), list) and len(v["values"]) == 1 else v
        for v in out
    ]


def _json(value: Any) -> Any:
    """Plain JSON, in the order given: a person reads this."""
    return json.loads(json.dumps(redact(value), default=str, ensure_ascii=False))


class Question(Params):
    name: str
    label: str
    type: Literal["text", "multiline", "number", "date", "select", "boolean"] = "text"
    required: bool = True
    options: list[dict[str, str]] = Field(default_factory=list)
    help: str = ""


class InputParams(Params):
    title: str = "Information needed"
    questions: list[Question] = Field(min_length=1)
    show: Any = None


@register
class AskPerson(Node[InputParams]):
    type, title, category = "input", "Ask for information", "People"
    description = "Waits for a person to fill in what is missing"
    params = InputParams
    outputs = {"answers": "The answers by name"}
    typical_seconds = 0

    async def run(self, p: InputParams, ctx: StepContext) -> NodeResult:
        if any(q.required and q.name not in ctx.answers for q in p.questions):
            raise NeedInput(p.title, [q.model_dump() for q in p.questions], {"show": p.show})
        return NodeResult({"answers": ctx.answers})


class NotifyParams(Params):
    title: str
    message: str = ""
    level: Literal["info", "success", "warning"] = "info"


@register
class Notify(Node[NotifyParams]):
    type, title, category = "notify", "Notification", "People"
    description = "Shows a message in the control centre"
    level = Level.PREPARE
    params = NotifyParams
    outputs = {"id": "Notification"}
    typical_seconds = 0

    async def run(self, p: NotifyParams, ctx: StepContext) -> NodeResult:
        ident = await ctx.runtime.notify(ctx.org_id, p.title, p.message, level=p.level, execution_id=ctx.execution_id)
        return NodeResult({"id": ident})


class VerifyItem(Params):
    description: str
    check: Condition


class VerifyParams(Params):
    checks: list[VerifyItem] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list, description="Files that must exist and not be empty")


@register
class Verify(Node[VerifyParams]):
    type, title, category = "verify", "Verification", "Logic"
    description = "Stops the run unless every statement is true"
    params = VerifyParams
    deferred = ("checks",)
    outputs = {"checks": "Each check with its outcome"}
    typical_seconds = 0

    async def run(self, p: VerifyParams, ctx: StepContext) -> NodeResult:
        results = []
        for item in p.checks:
            ok, left, right = test(item.check, ctx.scope)
            results.append({"description": item.description, "ok": ok, "found": left, "expected": right})
        for name in p.files:
            try:
                size = ctx.path(name).stat().st_size
            except GeniiError:
                size = 0
            results.append({"description": f"{name} exists and is not empty", "ok": size > 0, "found": size})
        if failed := [r for r in results if not r["ok"]]:
            raise VerificationFailed("; ".join(f"not true: {r['description']}" for r in failed), checks=results)
        return NodeResult({"checks": results})


class TransformParams(Params):
    items: list[Any] | None = Field(None, description="A list to work through")
    where: ConditionGroup | None = Field(None, description="Keep only matching items, tested as {{ item }}")
    map: Any = Field(None, description="What each kept item becomes")
    sort_by: str | None = None
    descending: bool = False
    limit: int | None = Field(None, ge=1)
    sum: list[str] = Field(default_factory=list, description="Fields to add up")
    group_by: str | None = None
    set: dict[str, Any] = Field(default_factory=dict, description="Named values to pass on")


@register
class Transform(Node[TransformParams]):
    type, title, category = "transform", "Data transformation", "Data"
    description = "Filters, reshapes, sorts, groups and adds up lists, or prepares named values"
    params = TransformParams
    deferred = ("where", "map")
    outputs = {
        "items": "The resulting list",
        "count": "How many",
        "totals": "Sums",
        "groups": "Items by group",
        "values": "The named values",
    }
    typical_seconds = 0.2

    async def run(self, p: TransformParams, ctx: StepContext) -> NodeResult:
        rows = p.items or []
        if p.where:
            rows = [r for r in rows if test_group(p.where, {**ctx.scope, "item": r})[0]]
        if p.sort_by:
            by = p.sort_by
            present = [r for r in rows if _field(r, by) is not None]
            rows = sorted(present, key=lambda r: _field(r, by), reverse=p.descending) + [
                r for r in rows if r not in present
            ]
        rows = rows[: p.limit] if p.limit else rows
        totals = {name: round(sum(float(_field(r, name) or 0) for r in rows), 2) for name in p.sum}
        groups: dict[str, list[Any]] = {}
        for r in rows if p.group_by else []:
            groups.setdefault(str(_field(r, p.group_by or "")), []).append(r)
        if p.map is not None:
            rows = [resolve(p.map, {**ctx.scope, "item": r, "index": i}) for i, r in enumerate(rows)]
        return NodeResult({"items": rows, "count": len(rows), "totals": totals, "groups": groups, "values": p.set})


def _field(row: Any, path: str) -> Any:
    for part in path.split("."):
        row = row.get(part) if isinstance(row, dict) else None
    return row


class ArchiveParams(Params):
    files: list[str] = Field(min_length=1)
    folder: str = "archive"


@register
class Archive(Node[ArchiveParams]):
    type, title, category = "archive", "Archive", "Files"
    description = "Moves project files into an archive folder. It can be undone"
    level, scopes, reversible = Level.MODIFY, (Scope.FILES_MOVE,), True
    params = ArchiveParams
    outputs = {"files": "Where the files are now"}

    def files(self, p: ArchiveParams, ctx: StepContext) -> list[Any]:
        return [f for f in ctx.paths(p.files) if f.is_file()]

    def digests(self, p: ArchiveParams, ctx: StepContext) -> dict[str, str]:
        # After a crash some files may already have moved; what was approved is identified by name.
        out = {}
        for name in p.files:
            f = ctx.workspace.resolve(name, must_exist=False)
            out[name] = sha256_file(f) if f.is_file() else "moved"
        return out

    async def run(self, p: ArchiveParams, ctx: StepContext) -> NodeResult:
        target = ctx.workspace.resolve(p.folder, must_exist=False)
        target.mkdir(parents=True, exist_ok=True)
        moved = []
        for f in ctx.paths(p.files):
            before, digest = ctx.rel(f), sha256_file(f)
            to = unique_path(target / f.name)
            shutil.move(f, to)
            moved.append({"from": before, "to": ctx.rel(to), "sha256": digest})
        return NodeResult({"files": [m["to"] for m in moved]}, undo={"moved": moved})

    async def verify(self, p: ArchiveParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        assert result.undo
        same = all(sha256_file(ctx.path(m["to"])) == m["sha256"] for m in result.undo["moved"])
        return [Check("every file is in the archive unchanged", same)]

    async def undo(self, undo: dict[str, Any], ctx: StepContext) -> str:
        for m in undo["moved"]:
            back = ctx.workspace.resolve(m["from"], must_exist=False)
            if back.exists():
                raise ValidationFailed(f"'{m['from']}' exists again, so the archived copy was left where it is")
            back.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(ctx.path(m["to"]), back)
        return f"{len(undo['moved'])} files moved back"


class CompleteParams(Params):
    summary: str = "Completed"
    result: Any = None


@register
class Complete(Node[CompleteParams]):
    type, title, category = "complete", "Completion", "Start"
    description = "Marks the end of a run and records its result"
    params = CompleteParams
    outputs = {"summary": "Text", "result": "The recorded result"}
    typical_seconds = 0

    async def run(self, p: CompleteParams, ctx: StepContext) -> NodeResult:
        return NodeResult({"summary": p.summary, "result": p.result})

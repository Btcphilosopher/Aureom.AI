"""Checking, composing and laying out workflow definitions."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from pydantic import BaseModel, ValidationError

from ..core.errors import ValidationFailed
from ..security.permissions import Level
from ..security.secrets import _SENSITIVE_KEY, SECRET_PREFIX
from .definition import (
    CompletionCheck,
    Condition,
    Edge,
    Graph,
    InputSpec,
    NodeSpec,
    Position,
    WorkflowDefinition,
    references,
)
from .nodes import get_node, load_all

BUILT_IN = {"inputs", "steps", "today", "now", "execution", "trigger"}


class Problem(BaseModel):
    severity: str = "error"
    node: str | None = None
    field: str | None = None
    message: str


class ValidationReport(BaseModel):
    ok: bool
    problems: list[Problem]
    level: int
    level_label: str
    approvals: list[dict[str, Any]]
    applications: list[str]
    estimated_seconds: float


def validate(definition: WorkflowDefinition | dict[str, Any]) -> ValidationReport:
    """Everything that can be known before a run. Unknown types and bad references are found here."""
    problems: list[Problem] = []
    if isinstance(definition, dict):
        try:
            definition = WorkflowDefinition.model_validate(definition)
        except ValidationError as exc:
            problems = [Problem(field=".".join(map(str, e["loc"])), message=e["msg"]) for e in exc.errors()]
            return ValidationReport(ok=False, problems=problems, level=0, level_label="", approvals=[], applications=[], estimated_seconds=0)  # fmt: skip
    d = definition
    registry = load_all()

    def bad(message: str, node: str | None = None, field: str | None = None, severity: str = "error") -> None:
        problems.append(Problem(message=message, node=node, field=field, severity=severity))

    if not d.nodes:
        bad("the workflow has no steps")
    if not d.completion:
        bad("say how a run is known to be complete: at least one completion check is required")
    names = [i.name for i in d.inputs]
    if len(set(names)) < len(names):
        bad("two inputs share a name")
    ids = [n.id for n in d.walk()]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        bad(f"two steps share the id '{dup}'", dup)

    _check_graph(d, set(names), set(), False, bad)
    order = {n.id for n in d.nodes}
    for value, where in [(d.outputs, "outputs"), ([c.check.model_dump() for c in d.completion], "completion")]:
        for ref in references(value):
            _check_reference(ref, set(names), order, False, lambda m, w=where: bad(m, field=w))
    if d.schedule:
        if not croniter.is_valid(d.schedule.cron) or len(d.schedule.cron.split()) != 5:
            bad(f"'{d.schedule.cron}' is not a valid schedule", field="schedule")
        try:
            ZoneInfo(d.schedule.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            bad(f"'{d.schedule.timezone}' is not a known time zone", field="schedule")
    if d.trigger and d.trigger.input and d.trigger.input not in names:
        bad(f"the trigger fills an input '{d.trigger.input}' that does not exist", field="trigger")
    unattended = [
        i.name for i in d.inputs if i.required and i.default is None and not (d.trigger and d.trigger.input == i.name)
    ]
    if (d.schedule or d.trigger) and unattended:
        bad(
            f"runs that start by themselves need a value for: {', '.join(unattended)}",
            field="inputs",
            severity="warning",
        )

    known = [(n, registry[n.type]) for n in d.walk() if n.type in registry]
    level = max((int(r.level) for _, r in known), default=1)
    return ValidationReport(
        ok=not any(p.severity == "error" for p in problems), problems=problems, level=level, level_label=Level(level).label,
        approvals=[{"node": n.id, "name": n.name or r.title, "level": int(r.level)} for n, r in known
                   if r.level == Level.COMMIT or n.type == "approval"],
        applications=sorted({r.application for _, r in known if r.application != "GENII"}),
        estimated_seconds=round(sum(r.typical_seconds for _, r in known), 1),
    )  # fmt: skip


def _check_reference(ref: str, inputs: set[str], upstream: set[str], in_loop: bool, bad: Any) -> None:
    parts = re.findall(r"[^.\[\]?]+", ref)
    root = parts[0].strip() if parts else ""
    if root in ("item", "index"):
        if not in_loop:
            bad(f"'{{{{ {ref} }}}}' can only be used inside a loop")
    elif root not in BUILT_IN:
        bad(f"'{{{{ {ref} }}}}' does not start with inputs, steps, item, today, now, trigger or execution")
    elif root == "inputs" and (len(parts) < 2 or parts[1].strip() not in inputs):
        bad(f"'{{{{ {ref} }}}}' refers to an input that is not declared")
    elif root == "steps" and (len(parts) < 2 or parts[1].strip() not in upstream):
        bad(f"'{{{{ {ref} }}}}' refers to a step that does not run before this one")


def _check_graph(g: Graph, inputs: set[str], outer: set[str], in_loop: bool, bad: Any) -> None:
    registry = load_all()
    by_id = {n.id: n for n in g.nodes}
    for e in g.edges:
        if e.source not in by_id or e.target not in by_id:
            bad(f"a connection goes from '{e.source}' to '{e.target}', but one of them does not exist")
        elif e.source == e.target:
            bad("a step cannot be connected to itself", e.source)
        else:
            source = by_id[e.source]
            allowed = {*registry[source.type].ports, "error"} if source.type in registry else {e.port}
            if e.port not in allowed:
                bad(f"'{e.port}' is not an outcome of this step ({', '.join(sorted(allowed))})", e.source)
            if e.port == "error" and source.on_error != "route":
                bad("this step has an error connection but is not set to route errors", e.source)
    try:
        before = ancestors(g)
    except ValidationFailed as exc:
        bad(exc.message)
        return
    for n in g.nodes:
        node = registry.get(n.type)
        if node is None:
            bad(f"there is no block of type '{n.type}'", n.id)
            continue
        if n.on_error == "route" and not any(e.source == n.id and e.port == "error" for e in g.edges):
            bad("errors are routed, but nothing is connected to the error outcome", n.id)
        for path, value in _literals(n.params):
            if _SENSITIVE_KEY.search(path.rsplit(".", 1)[-1]) and isinstance(value, str) and value and not value.startswith(SECRET_PREFIX) and "{{" not in value:  # fmt: skip
                bad(f"store this value as a secret and refer to it as {SECRET_PREFIX}name", n.id, path)
        for name, value in n.params.items():
            # A loop's 'collect' and deferred settings are evaluated once per item.
            per_item = in_loop or name in node.deferred or (n.type == "loop" and name == "collect")
            inside = {b.id for b in n.body.nodes} if n.body and name == "collect" else set()
            for ref in references(value):
                _check_reference(ref, inputs, before[n.id] | outer | inside, per_item, lambda m, i=n.id: bad(m, i))
        if (
            "allowed_domains" in node.params.model_fields
            and references(n.params.get("url"))
            and not n.params.get("allowed_domains")
        ):
            bad("the address comes from data, so list the domains this step may visit", n.id, "allowed_domains")
        for error in param_errors(node.params, n.params):
            bad(error[1], n.id, error[0])
        if n.type == "loop":
            if not n.body or not n.body.nodes:
                bad("the loop has no steps inside it", n.id)
            else:
                _check_graph(n.body, inputs, before[n.id] | outer, True, bad)
        elif n.body:
            bad("only a loop can contain steps", n.id)
        if n.type == "approval":
            after = {x for x, up in before.items() if n.id in up}
            for covered in n.params.get("covers") or []:
                if covered not in after:
                    bad(f"the approval covers '{covered}', which does not come after it", n.id, "covers")


def _literals(value: Any, prefix: str = "") -> list[tuple[str, Any]]:
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in _literals(v, f"{prefix}.{k}" if prefix else str(k))]
    if isinstance(value, list):
        return [x for i, v in enumerate(value) for x in _literals(v, f"{prefix}.{i}")]
    return [(prefix, value)]


def param_errors(model: type[BaseModel], params: dict[str, Any]) -> list[tuple[str, str]]:
    """Schema errors, ignoring values that are references and so are only known during a run."""
    try:
        model.model_validate(params)
        return []
    except ValidationError as exc:
        out = []
        for e in exc.errors():
            value = e.get("input")
            if e["type"] != "extra_forbidden" and e["type"] != "missing" and references(value):
                continue
            out.append((".".join(str(x) for x in e["loc"]), e["msg"].removeprefix("Value error, ")))
        return out


def ancestors(g: Graph) -> dict[str, set[str]]:
    """Every step that runs before each step. Raises when the connections form a circle."""
    incoming: dict[str, list[str]] = defaultdict(list)
    for e in g.edges:
        incoming[e.target].append(e.source)
    done: dict[str, set[str]] = {}
    visiting: set[str] = set()

    def visit(i: str) -> set[str]:
        if i in done:
            return done[i]
        if i in visiting:
            raise ValidationFailed(f"the connections form a circle through '{i}'; use a loop block to repeat steps")
        visiting.add(i)
        found: set[str] = set()
        for source in incoming[i]:
            found |= {source} | visit(source)
        visiting.discard(i)
        done[i] = found
        return found

    for n in g.nodes:
        visit(n.id)
    return done


def layout(g: Graph) -> None:
    """Give every step a position: columns by depth, evenly spaced rows."""
    before = ancestors(g)
    depth: dict[str, int] = {}
    incoming: dict[str, list[str]] = defaultdict(list)
    for e in g.edges:
        incoming[e.target].append(e.source)
    for n in sorted(g.nodes, key=lambda n: len(before[n.id])):
        depth[n.id] = 1 + max((depth[s] for s in incoming[n.id]), default=-1)
    rows: dict[int, int] = defaultdict(int)
    for n in g.nodes:
        column = depth[n.id]
        n.position = Position(x=column * 270, y=rows[column] * 130)
        rows[column] += 1
        if n.body:
            layout(n.body)


class Builder:
    """Composes a definition step by step; each step follows the previous one unless told otherwise."""

    def __init__(self, name: str, description: str = "") -> None:
        self.definition = WorkflowDefinition(name=name, description=description)
        self._last: str | None = None

    def input(self, name: str, type: Any = "text", label: str = "", **kw: Any) -> Builder:
        self.definition.inputs.append(
            InputSpec(name=name, type=type, label=label or name.replace("_", " ").capitalize(), **kw)
        )
        return self

    def step(self, id: str, type: str, name: str = "", *, after: str | list[str] | None = None, port: str | None = None, **spec: Any) -> Builder:  # fmt: skip
        params = spec.pop("params", {})
        body = spec.pop("body", None)
        node = NodeSpec(id=id, type=type, name=name or get_node(type).title, params=params, body=body.graph() if body else None, **spec)  # fmt: skip
        self.definition.nodes.append(node)
        sources = (
            [after] if isinstance(after, str) else after if after is not None else ([self._last] if self._last else [])
        )
        for source in sources:
            # Without a named outcome, follow the ordinary one: 'default', or 'approved' after an approval.
            ordinary = get_node(next(n.type for n in self.definition.nodes if n.id == source)).ports[0]
            self.definition.edges.append(Edge(source=source, target=id, port=port or ordinary))
        self._last = id
        return self

    def link(self, source: str, target: str, port: str = "default") -> Builder:
        self.definition.edges.append(Edge(source=source, target=target, port=port))
        return self

    def output(self, **values: Any) -> Builder:
        self.definition.outputs.update(values)
        return self

    def complete_when(self, description: str, left: Any, op: Any, right: Any = None) -> Builder:
        self.definition.completion.append(
            CompletionCheck(description=description, check=Condition(left=left, op=op, right=right))
        )
        return self

    def graph(self) -> Graph:
        return Graph(nodes=self.definition.nodes, edges=self.definition.edges)

    def build(self) -> WorkflowDefinition:
        layout(self.definition)
        report = validate(self.definition)
        if not report.ok:
            raise ValidationFailed("the workflow is not valid: " + "; ".join(p.message for p in report.problems), problems=[p.model_dump() for p in report.problems])  # fmt: skip
        return self.definition

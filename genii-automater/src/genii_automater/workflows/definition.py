"""The workflow document: typed nodes, edges, inputs, outputs and completion criteria.

Values flow between steps through ``{{ path }}`` references. A reference is a plain lookup: nothing is
evaluated, and text that arrives from a document is never itself scanned for references.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.errors import ValidationFailed

NODE_ID = r"^[a-z][a-z0-9_]{0,59}$"
_REF = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_PATH = re.compile(r"^[A-Za-z_][\w-]*(\.[\w -]+|\[\d+\])*\??$")
_PART = re.compile(r"[^.\[\]]+|\[\d+\]")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RetryPolicy(_Model):
    attempts: int = Field(3, ge=1, le=10)
    delay: float = Field(2.0, ge=0, le=600, description="Seconds before the first retry")
    backoff: float = Field(2.0, ge=1, le=10)


class Condition(_Model):
    left: Any = None
    op: Literal[
        "eq", "ne", "gt", "ge", "lt", "le", "contains", "not_contains", "in", "exists", "empty", "not_empty", "is_true", "is_false",
    ]  # fmt: skip
    right: Any = None


class ConditionGroup(_Model):
    all: list[Condition] = Field(default_factory=list)
    any: list[Condition] = Field(default_factory=list)

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if not self.all and not self.any:
            raise ValueError("give at least one condition")
        return self


class Position(_Model):
    x: float
    y: float


class NodeSpec(_Model):
    id: str = Field(pattern=NODE_ID)
    type: str
    name: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    timeout: float | None = Field(None, gt=0, le=6 * 3600)
    on_error: Literal["fail", "continue", "route"] = Field(
        "fail", description="'route' follows the edge on the 'error' port"
    )
    position: Position | None = None
    #: Steps repeated by a loop node.
    body: Graph | None = None


class Edge(_Model):
    source: str
    target: str
    port: str = "default"


class Graph(_Model):
    nodes: list[NodeSpec] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)

    def node(self, node_id: str) -> NodeSpec | None:
        return next((n for n in self.nodes if n.id == node_id), None)

    def walk(self) -> Iterator[NodeSpec]:
        for n in self.nodes:
            yield n
            if n.body:
                yield from n.body.walk()


class InputSpec(_Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    label: str = ""
    type: Literal["text", "number", "boolean", "date", "file", "files", "folder", "list", "object"] = "text"
    required: bool = True
    default: Any = None
    description: str = ""


class CompletionCheck(_Model):
    """A statement that must be true for the run to count as completed."""

    description: str
    check: Condition


class ScheduleSpec(_Model):
    cron: str
    timezone: str = "UTC"


class TriggerSpec(_Model):
    """An event that starts a run."""

    kind: Literal["folder", "email", "webhook"]
    #: folder: {"path", "pattern"}; email: {"account", "text", "sender"}; webhook: {}
    config: dict[str, Any] = Field(default_factory=dict)
    #: Which workflow input receives the event's payload.
    input: str | None = None


class WorkflowDefinition(Graph):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    inputs: list[InputSpec] = Field(default_factory=list)
    outputs: dict[str, Any] = Field(default_factory=dict)
    completion: list[CompletionCheck] = Field(default_factory=list)
    timeout: float = Field(
        3600, gt=0, le=24 * 3600, description="Seconds of working time, not counting time spent waiting for people"
    )
    concurrency: int = Field(4, ge=1, le=16)
    schedule: ScheduleSpec | None = None
    trigger: TriggerSpec | None = None


# --- references ----------------------------------------------------------------------------------


def references(value: Any) -> list[str]:
    """Every ``{{ path }}`` inside a parameter value."""
    if isinstance(value, str):
        return [m.group(1) for m in _REF.finditer(value)]
    if isinstance(value, dict):
        return [r for v in value.values() for r in references(v)]
    if isinstance(value, list):
        return [r for v in value for r in references(v)]
    return []


def lookup(path: str, scope: dict[str, Any]) -> Any:
    optional = path.endswith("?")
    clean = path.rstrip("?").strip()
    if not _PATH.match(clean):
        raise ValidationFailed(f"'{{{{ {path} }}}}' is not a valid reference")
    current: Any = scope
    for part in _PART.findall(clean):
        try:
            if part.startswith("["):
                current = current[int(part[1:-1])]
            elif isinstance(current, dict):
                current = current[part]
            elif isinstance(current, list) and part == "count":
                current = len(current)
            else:
                raise KeyError(part)
        except (KeyError, IndexError, TypeError):
            if optional:
                return None
            raise ValidationFailed(f"'{{{{ {path} }}}}' has no value: '{part}' is missing") from None
    return current


def resolve(value: Any, scope: dict[str, Any]) -> Any:
    """Substitute references once. A string that is only a reference keeps the referenced type."""
    if isinstance(value, str):
        whole = _REF.fullmatch(value.strip())
        if whole:
            return lookup(whole.group(1), scope)
        return _REF.sub(lambda m: _text(lookup(m.group(1), scope)), value)
    if isinstance(value, dict):
        return {k: resolve(v, scope) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, scope) for v in value]
    return value


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:g}" if value.is_integer() else str(value)
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    return str(value)


def test(condition: Condition, scope: dict[str, Any]) -> tuple[bool, Any, Any]:
    """Evaluate a condition; returns the outcome with both resolved sides, for the record."""
    try:
        left = resolve(condition.left, scope)
    except ValidationFailed:
        if condition.op in ("exists", "empty", "not_empty"):
            return condition.op == "empty", None, None
        raise
    right = resolve(condition.right, scope)
    op = condition.op
    if op == "exists":
        return left is not None, left, None
    if op in ("empty", "not_empty"):
        empty = left is None or (hasattr(left, "__len__") and len(left) == 0)
        return empty == (op == "empty"), left, None
    if op in ("is_true", "is_false"):
        return (left is True or str(left).lower() in ("true", "yes", "1")) == (op == "is_true"), left, None
    if op in ("eq", "ne"):
        same = _comparable(left) == _comparable(right)
        return same == (op == "eq"), left, right
    if op in ("contains", "not_contains"):
        holds = str(right).lower() in left.lower() if isinstance(left, str) else right in (left or [])
        return holds == (op == "contains"), left, right
    if op == "in":
        return left in (right or []), left, right
    a, b = _comparable(left), _comparable(right)
    if type(a) is not type(b) or not isinstance(a, float | str):
        raise ValidationFailed(f"cannot compare {left!r} with {right!r}")
    return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op], left, right  # type: ignore[operator]


def _comparable(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", ""))
        except ValueError:
            return value.strip().lower()
    return value


def test_group(group: ConditionGroup, scope: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    results = []
    outcomes: dict[str, list[bool]] = {"all": [], "any": []}
    for mode, conditions in (("all", group.all), ("any", group.any)):
        for c in conditions:
            ok, left, right = test(c, scope)
            outcomes[mode].append(ok)
            results.append({"left": left, "op": c.op, "right": right, "ok": ok})
    return all(outcomes["all"]) and (not outcomes["any"] or any(outcomes["any"])), results

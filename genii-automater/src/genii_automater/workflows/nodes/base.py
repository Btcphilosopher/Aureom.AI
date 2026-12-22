"""What every block provides: parameters, permission level, preview, execution, verification and undo."""

from __future__ import annotations

import builtins
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ConfigDict

from ...core.errors import ValidationFailed
from ...security.isolation import Workspace, safe_filename, sha256_file, unique_path
from ...security.permissions import Identity, Level, Operation, Scope

if TYPE_CHECKING:
    from ...core.runtime import Runtime
    from ..definition import Graph


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class NodeResult:
    output: dict[str, Any]
    port: str = "default"
    #: What ``Node.undo`` needs to reverse this step.
    undo: dict[str, Any] | None = None


@dataclass
class Check:
    """One verifiable statement about what a step did."""

    description: str
    ok: bool
    detail: Any = None


@dataclass
class StepContext:
    """Everything a node may use. Files outside the workspace cannot be named through it."""

    runtime: Runtime
    identity: Identity
    project_id: str
    execution_id: str
    step_key: str
    workspace: Workspace
    outdir: Path
    test_mode: bool = False
    #: What the approver supplied with the approval, such as declarations on a form.
    approval_response: dict[str, Any] = field(default_factory=dict)
    #: Answers a person has given to this step's questions.
    answers: dict[str, Any] = field(default_factory=dict)
    progress: Callable[[str], Awaitable[None]] = lambda message: _nothing()
    #: References available to this step, for nodes that evaluate conditions or repeat over items.
    scope: dict[str, Any] = field(default_factory=dict)
    #: The steps around this one and the prefix of their keys, so an approval can cover later steps.
    graph: Graph | None = None
    prefix: str = ""

    @property
    def org_id(self) -> str:
        return self.identity.org_id

    def path(self, value: str | Path) -> Path:
        return self.workspace.resolve(value)

    def paths(self, value: str | list[str]) -> list[Path]:
        return [self.path(v) for v in ([value] if isinstance(value, str) else value)]

    def new_file(self, name: str, subdir: str = "") -> Path:
        """A path in this run's output folder that does not exist yet."""
        folder = self.outdir / subdir if subdir else self.outdir
        folder.mkdir(parents=True, exist_ok=True)
        return unique_path(folder / safe_filename(name))

    def rel(self, path: Path | str) -> str:
        """The workspace-relative form used in step outputs, previews and the audit trail."""
        return self.workspace.relative(Path(path))


async def _nothing() -> None:
    return None


class NeedInput(Exception):
    """The step cannot go on without answers only a person has."""

    def __init__(self, title: str, fields: list[dict[str, Any]], context: dict[str, Any] | None = None) -> None:
        super().__init__(title)
        self.title, self.fields, self.context = title, fields, context or {}


class Node[P: Params](ABC):
    type: ClassVar[str]
    title: ClassVar[str]
    category: ClassVar[str]
    description: ClassVar[str]
    application: ClassVar[str] = "GENII"
    level: ClassVar[Level] = Level.READ
    scopes: ClassVar[tuple[Scope, ...]] = ()
    #: Safe to run again after a crash or timeout. Steps that are not go through the commit ledger.
    idempotent: ClassVar[bool] = True
    reversible: ClassVar[bool] = False
    ports: ClassVar[tuple[str, ...]] = ("default",)
    #: Settings holding references the node resolves itself, item by item.
    deferred: ClassVar[tuple[str, ...]] = ()
    params: ClassVar[builtins.type[Params]]
    outputs: ClassVar[dict[str, str]] = {}
    #: Rough time in seconds, used for the estimate shown before a run.
    typical_seconds: ClassVar[float] = 2.0
    timeout: ClassVar[float | None] = None

    def operation(self, p: P, ctx: StepContext) -> Operation:
        return Operation(
            self.type, self.level, self.scopes, self.title, self.application, self.idempotent, self.reversible
        )

    async def preview(self, p: P, ctx: StepContext) -> dict[str, Any]:
        """What the approver sees. It must show everything that will happen."""
        return p.model_dump(mode="json")

    def files(self, p: P, ctx: StepContext) -> list[Path]:
        """Files the approval must cover; their content is part of what is approved."""
        return []

    def commit_key(self, p: P, ctx: StepContext) -> str | None:
        """Identifies the real-world act, so the same act is not carried out twice by different runs."""
        return None

    @abstractmethod
    async def run(self, p: P, ctx: StepContext) -> NodeResult: ...

    async def verify(self, p: P, result: NodeResult, ctx: StepContext) -> list[Check]:
        return []

    async def undo(self, undo: dict[str, Any], ctx: StepContext) -> str:
        raise ValidationFailed(f"'{self.title}' cannot be undone")

    def digests(self, p: P, ctx: StepContext) -> dict[str, str]:
        return {ctx.rel(f): sha256_file(f) for f in self.files(p, ctx)}


REGISTRY: dict[str, Node[Any]] = {}


def register(cls: type[Node[Any]]) -> type[Node[Any]]:
    if cls.type in REGISTRY:
        raise RuntimeError(f"duplicate node type {cls.type}")
    REGISTRY[cls.type] = cls()
    return cls


def get_node(node_type: str) -> Node[Any]:
    load_all()
    if node_type not in REGISTRY:
        raise ValidationFailed(f"there is no block of type '{node_type}'")
    return REGISTRY[node_type]


def load_all() -> dict[str, Node[Any]]:
    from . import browser, control, data, desktop, documents, email, forms, office  # noqa: F401

    return REGISTRY


def catalogue() -> list[dict[str, Any]]:
    """The node library: what the builder offers and what the planner may use."""
    return [
        {
            "type": n.type, "title": n.title, "category": n.category, "description": n.description, "application": n.application,
            "level": int(n.level), "level_label": n.level.label, "ports": list(n.ports), "outputs": n.outputs,
            "reversible": n.reversible, "typical_seconds": n.typical_seconds, "schema": n.params.model_json_schema(),
        }
        for n in load_all().values()
    ]  # fmt: skip

"""The adapter contract. A connector states what it can do before it is allowed to do it."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ConfigDict, ValidationError

from ..core.errors import NotFound, ValidationFailed
from ..security.isolation import Workspace
from ..security.permissions import Level, Scope

if TYPE_CHECKING:
    from ..config import Settings


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnyParams(BaseModel):
    model_config = ConfigDict(extra="allow")


def default_scopes(level: Level) -> tuple[Scope, ...]:
    if level <= Level.PREPARE:
        return (Scope.CONNECTOR_READ,)
    return (Scope.CONNECTOR_WRITE,) if level == Level.MODIFY else (Scope.CONNECTOR_COMMIT,)


@dataclass(frozen=True)
class OperationSpec:
    name: str
    level: Level
    description: str
    params: type[BaseModel] = AnyParams
    returns: str = ""
    idempotent: bool = True
    scopes: tuple[Scope, ...] = ()
    #: Parameter names that identify the real-world act, used to prevent duplicates across runs.
    key: tuple[str, ...] = ()
    undo: str = ""

    def required_scopes(self) -> tuple[Scope, ...]:
        return self.scopes or default_scopes(self.level)


@dataclass
class CallContext:
    workspace: Workspace
    outdir: Any
    execution_id: str = ""


@dataclass
class RateLimit:
    calls: int
    seconds: float
    _times: deque[float] = field(default_factory=deque)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            while self._times and now - self._times[0] > self.seconds:
                self._times.popleft()
            if len(self._times) >= self.calls:
                await asyncio.sleep(self.seconds - (now - self._times[0]))
                self._times.popleft()
            self._times.append(time.monotonic())

    def describe(self) -> str:
        return f"{self.calls} requests per {self.seconds:g} seconds"


class Connector(ABC):
    kind: ClassVar[str]
    title: ClassVar[str]
    category: ClassVar[str]
    auth: ClassVar[str]
    config: ClassVar[type[BaseModel]]
    rate: ClassVar[tuple[int, float]] = (60, 60.0)
    errors: ClassVar[str] = "Failures before a request is accepted are retried. An unclear result of a write is never repeated without a person."  # fmt: skip
    #: How this adapter has been exercised. Shown wherever the connector is listed.
    tested: ClassVar[str] = "Tested against a real local service."
    #: Which operation searches, drafts and sends mail, for connectors that handle mail.
    mail: ClassVar[dict[str, str]] = {}

    def __init__(self, name: str, config: dict[str, Any], settings: Settings) -> None:
        self.name, self.settings = name, settings
        try:
            self.cfg: Any = self.config.model_validate(config)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            raise ValidationFailed(f"the settings for connector '{name}' are not valid: {problems}") from exc
        self.limit = RateLimit(*self.rate)

    @property
    def mail_abilities(self) -> set[str]:
        """What this account can do as it is set up: search, save_draft, send."""
        return set(self.mail)

    @property
    def address(self) -> str:
        """The mail address messages are sent from, for connectors that handle mail."""
        return ""

    @classmethod
    @abstractmethod
    def standard_operations(cls) -> list[OperationSpec]: ...

    def operations(self) -> dict[str, OperationSpec]:
        return {o.name: o for o in self.standard_operations()}

    def operation(self, name: str) -> OperationSpec:
        ops = self.operations()
        if name not in ops:
            raise NotFound(f"connector '{self.name}' has no operation '{name}'; it offers {', '.join(ops) or 'none'}")
        return ops[name]

    @abstractmethod
    async def check(self) -> str:
        """Prove that the connection works, reading only. Returns what was confirmed."""

    @abstractmethod
    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]: ...

    def shown(self, op: OperationSpec, params: dict[str, Any]) -> dict[str, Any]:
        """The parameters as an approver reads them. Nothing that will be sent may be missing."""
        return params

    def undo_params(self, op: OperationSpec, params: dict[str, Any], out: dict[str, Any]) -> dict[str, Any] | None:
        """What the reversing operation is called with. None when there is nothing to reverse."""
        return {"id": out["id"]} if "id" in out else {}

    def commit_key(self, op: OperationSpec, params: dict[str, Any]) -> str | None:
        found = [str(_dig(params, k)) for k in op.key if _dig(params, k) not in (None, "")]
        return f"{self.name}:{op.name}:{'|'.join(found)}" if found and len(found) == len(op.key) else None

    @classmethod
    def manifest(cls) -> dict[str, Any]:
        return {
            "kind": cls.kind, "title": cls.title, "category": cls.category, "auth": cls.auth, "error_handling": cls.errors,
            "rate_limit": RateLimit(*cls.rate).describe(), "tested": cls.tested,
            "audit": "Every call is recorded with its operation, parameters (credentials removed), level, approval and result.",
            "config_schema": cls.config.model_json_schema(), "operations": [describe(o) for o in cls.standard_operations()],
        }  # fmt: skip

    async def close(self) -> None:
        return None


def _dig(params: dict[str, Any], path: str) -> Any:
    value: Any = params
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def describe(o: OperationSpec) -> dict[str, Any]:
    return {
        "name": o.name, "level": int(o.level), "level_label": o.level.label, "description": o.description, "returns": o.returns,
        "permissions": [s.value for s in o.required_scopes()], "input_schema": o.params.model_json_schema(), "repeatable": o.idempotent,
        "reversible": bool(o.undo),
    }  # fmt: skip


def validated(op: OperationSpec, params: dict[str, Any]) -> Any:
    try:
        return op.params.model_validate(params)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ValidationFailed(f"'{op.name}' cannot run: {problems}") from exc

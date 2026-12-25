"""The energy system and the operations that change it."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from typing import Any, Literal, TypeVar

from pydantic import Field, ValidationError, model_validator

from genii_energy.fields import Q, Strict
from genii_energy.model.components import KINDS, AnyComponent, Bus, Component

C = TypeVar("C", bound=Component)


class ModelError(ValueError):
    """An operation cannot be applied. Nothing has changed."""

    def __init__(self, message: str, problems: list[str] | None = None):
        super().__init__(message)
        self.problems = problems or [message]


class EnergySystem(Strict):
    """All components of one system, by identifier. Change it with `apply`, which returns a new system."""

    name: str = "Untitled system"
    description: str = ""
    frequency_hz: float = Q(50.0, "Hz", "Nominal frequency", gt=0)
    base_mva: float = Q(100.0, "MVA", "Per-unit base", gt=0)
    synthetic: bool = Field(False, description="True when the system is invented and represents no real network")
    components: dict[str, AnyComponent] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _keys(self) -> EnergySystem:
        for key, component in self.components.items():
            if key != component.id:
                raise ValueError(f"Component '{component.id}' is stored under the identifier '{key}'")
        return self

    # --- Reading ---

    def of(self, *kinds: type[C], active: bool = True) -> Iterator[C]:
        for component in self.components.values():
            if isinstance(component, kinds) and (component.active or not active):
                yield component

    def get(self, id_: str, kind: type[C] = Component) -> C:  # type: ignore[assignment]
        component = self.components.get(id_)
        if component is None:
            raise ModelError(f"There is no component '{id_}'")
        if not isinstance(component, kind):
            raise ModelError(f"'{id_}' is a {component.kind}, not a {kind.__name__}")
        return component

    def find_bus(self, v_kv: float | None = None) -> Bus | None:
        buses = list(self.of(Bus))
        if v_kv is not None:
            buses = [b for b in buses if abs(b.v_nom_kv - v_kv) / v_kv < 0.02]
        return buses[0] if buses else None

    def free_id(self, wanted: str) -> str:
        if wanted not in self.components:
            return wanted
        n = 2
        while f"{wanted}-{n}" in self.components:
            n += 1
        return f"{wanted}-{n}"

    def digest(self) -> str:
        """SHA-256 of the canonical document. Two systems with the same digest give the same results."""
        document = self.model_dump(mode="json", exclude_defaults=False)
        return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    # --- Changing ---

    def apply(self, operations: Iterable[ModelOperation]) -> EnergySystem:
        """Apply all operations or none, and return the new system."""
        components: dict[str, Any] = dict(self.components)
        operations = list(operations)
        for number, op in enumerate(operations, 1):
            before = f"Change {number} of {len(operations)}: " if len(operations) > 1 else ""
            try:
                _apply_one(components, op)
            except ValidationError as e:
                problems = [_in_words(components, op, err) for err in e.errors()]
                raise ModelError(f"{before}{'; '.join(problems)}", problems) from None
            except ModelError as e:
                raise ModelError(f"{before}{e}", e.problems) from None
        missing = [
            f"'{c.id}' refers to '{target}' in {field}, which does not exist"
            for c in components.values()
            for field, target in c.references().items()
            if target not in components
        ]
        if missing:
            raise ModelError("; ".join(missing), missing)
        return self.model_copy(update={"components": components})


class ModelOperation(Strict):
    """One change to a system."""

    op: Literal["add", "update", "remove"]
    id: str | None = None
    kind: str | None = Field(None, description="Component kind, for add")
    values: dict[str, Any] = Field(default_factory=dict)
    cascade: bool = Field(False, description="For remove: also remove what is connected to it")


def _in_words(components: dict[str, Any], op: ModelOperation, error: Any) -> str:
    """A refused value, named the way the forms name it."""
    old = components.get(op.id or "")
    kind = type(old) if old is not None and op.op == "update" else KINDS.get(op.kind or "")
    field = str(error["loc"][0]) if error["loc"] else ""
    info = kind.model_fields.get(field) if kind else None
    name = (old.name if old is not None and op.op == "update" else op.values.get("name")) or op.id or op.kind
    says = str(error["msg"]).replace("Input should be", "must be").replace("Field required", "is missing").removeprefix("Value error, ")
    return f"{name}: {(info.title if info and info.title else field.replace('_', ' ')).lower() + ' ' if field else ''}{says}"


def _apply_one(components: dict[str, Any], op: ModelOperation) -> None:
    if op.op == "add":
        kind = op.kind or op.values.get("kind")
        if kind not in KINDS:
            raise ModelError(f"Unknown component kind '{kind}'")
        values = {**op.values, "kind": kind}
        if op.id:
            values["id"] = op.id
        component = KINDS[kind].model_validate(values)
        if component.id in components:
            raise ModelError(f"'{component.id}' already exists")
        components[component.id] = component
        return
    if op.id is None or op.id not in components:
        raise ModelError(f"There is no component '{op.id}'")
    current = components[op.id]
    if op.op == "update":
        if op.values.get("id", op.id) != op.id or op.values.get("kind", current.kind) != current.kind:
            raise ModelError("The identifier and kind of a component cannot change")
        data = current.model_dump()
        data.update(op.values)
        # A field somebody sets is no longer assumed.
        if "assumed" not in op.values:
            data["assumed"] = {k: v for k, v in current.assumed.items() if k not in op.values}
        components[op.id] = type(current).model_validate(data)
        return
    doomed = {op.id}
    while True:
        more = {c.id for c in components.values() if c.id not in doomed and doomed & set(c.references().values())}
        if not more:
            break
        if not op.cascade:
            raise ModelError(f"Still connected to '{op.id}': {', '.join(sorted(more))}")
        doomed |= more
    for id_ in doomed:
        del components[id_]


def diff(old: EnergySystem, new: EnergySystem) -> list[dict[str, Any]]:
    """What changed between two systems, field by field."""
    changes: list[dict[str, Any]] = []
    for id_ in sorted(old.components.keys() | new.components.keys()):
        a, b = old.components.get(id_), new.components.get(id_)
        if a is None or b is None:
            component = b or a
            changes.append(
                {
                    "change": "added" if a is None else "removed",
                    "id": id_,
                    "kind": component.kind,
                    "name": component.name,
                }
            )
        elif a != b:
            da, db = a.model_dump(mode="json"), b.model_dump(mode="json")
            fields = {k: {"from": da[k], "to": db[k]} for k in db if da.get(k) != db[k] and k != "assumed"}
            if fields:
                changes.append({"change": "changed", "id": id_, "kind": b.kind, "name": b.name, "fields": fields})
    return changes

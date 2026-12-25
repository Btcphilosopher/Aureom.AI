"""Typed engineering fields: a Pydantic field that knows its unit and how people refer to it."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.fields import FieldInfo


def Q(
    default: Any,
    unit: str,
    title: str,
    *,
    hints: tuple[str, ...] = (),
    primary: bool = False,
    advanced: bool = False,
    description: str | None = None,
    **limits: Any,
) -> Any:
    """A quantity in the internal unit `unit`.

    `hints` are words that point at this field when they stand next to a number in an instruction. `primary` marks the
    field that takes a quantity of this dimension when no hint decides.
    """
    extra: dict[str, Any] = {"unit": unit}
    if hints:
        extra["hints"] = list(hints)
    if primary:
        extra["primary"] = True
    if advanced:
        extra["advanced"] = True
    return Field(default, title=title, description=description, json_schema_extra=extra, **limits)


def P(default: Any, title: str, *, hints: tuple[str, ...] = (), advanced: bool = False, **kw: Any) -> Any:
    """A field without a unit: a choice, a count, a switch."""
    extra: dict[str, Any] = {}
    if hints:
        extra["hints"] = list(hints)
    if advanced:
        extra["advanced"] = True
    return Field(default, title=title, json_schema_extra=extra or None, **kw)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, use_attribute_docstrings=True)


def unit_of(field: FieldInfo) -> str | None:
    extra = field.json_schema_extra
    return extra.get("unit") if isinstance(extra, dict) else None  # type: ignore[return-value]


def hints_of(field: FieldInfo) -> list[str]:
    extra = field.json_schema_extra
    return list(extra.get("hints", [])) if isinstance(extra, dict) else []  # type: ignore[arg-type]


def is_primary(field: FieldInfo) -> bool:
    extra = field.json_schema_extra
    return bool(extra.get("primary")) if isinstance(extra, dict) else False

"""Declarative parameter specifications with validation and coercion.

Used for modifier parameters, light/camera fields and engine-protocol
operation parameters. Stdlib only.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence


class ParamError(ValueError):
    pass


@dataclass(frozen=True)
class Param:
    kind: str                     # float | int | bool | str | enum | vec3 | color | ref | list | dict | optional_ref
    default: Any = None
    min: float | None = None
    max: float | None = None
    choices: Sequence[str] | None = None
    label: str = ""
    unit: str = ""
    required: bool = False
    nullable: bool = False

    def coerce(self, name: str, value: Any) -> Any:
        if value is None:
            if self.nullable or self.kind == "optional_ref":
                return None
            raise ParamError(f"{name} is required")
        k = self.kind
        if k == "bool":
            if not isinstance(value, bool):
                raise ParamError(f"{name} must be true or false")
            return value
        if k in ("float", "int"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ParamError(f"{name} must be a number")
            if k == "int":
                if float(value) != int(value):
                    raise ParamError(f"{name} must be a whole number")
                value = int(value)
            else:
                value = float(value)
            if not math.isfinite(value):
                raise ParamError(f"{name} must be finite")
            if self.min is not None and value < self.min:
                raise ParamError(f"{name}={value} is below the minimum {self.min}")
            if self.max is not None and value > self.max:
                raise ParamError(f"{name}={value} is above the maximum {self.max}")
            return value
        if k in ("vec3", "color"):
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                raise ParamError(f"{name} must be three numbers")
            out = []
            for i, v in enumerate(value):
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    raise ParamError(f"{name}[{i}] must be a finite number")
                v = float(v)
                if k == "color" and v < 0:
                    raise ParamError(f"{name}[{i}] colour components cannot be negative")
                out.append(v)
            return out
        if k == "vec2":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise ParamError(f"{name} must be two numbers")
            return [float(v) for v in value]
        if k == "enum":
            if value not in (self.choices or ()):
                raise ParamError(f"{name}={value!r} is not one of {list(self.choices or ())}")
            return value
        if k in ("str", "ref", "optional_ref"):
            if not isinstance(value, str):
                raise ParamError(f"{name} must be a string")
            return value
        if k == "list":
            if not isinstance(value, list):
                raise ParamError(f"{name} must be a list")
            return value
        if k == "dict":
            if not isinstance(value, dict):
                raise ParamError(f"{name} must be an object")
            return value
        raise ParamError(f"unsupported parameter kind {k}")


def validate_params(spec: dict[str, Param], params: dict | None, *, context: str = "",
                    allow_unknown: bool = False, fill_defaults: bool = True) -> dict:
    params = dict(params or {})
    prefix = f"{context}." if context else ""
    if not allow_unknown:
        unknown = set(params) - set(spec)
        if unknown:
            raise ParamError(f"{context or 'parameters'}: unknown field(s) {sorted(unknown)}")
    out = {}
    for name, p in spec.items():
        if name in params:
            out[name] = p.coerce(prefix + name, params[name])
        elif p.required:
            raise ParamError(f"{prefix}{name} is required")
        elif fill_defaults:
            d = p.default
            out[name] = list(d) if isinstance(d, (list, tuple)) else d
    if allow_unknown:
        for k, v in params.items():
            out.setdefault(k, v)
    return out

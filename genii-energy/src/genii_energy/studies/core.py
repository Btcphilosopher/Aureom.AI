"""Studies: one typed input, one typed result, one record.

An engine publishes what it can do as studies. The API, the language layer, the reports and the interface know nothing
about engines; they know studies. A result is made only by running one.
"""

from __future__ import annotations

import math
import platform
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field, ValidationError

from genii_energy import __version__
from genii_energy.fields import Strict
from genii_energy.model.system import EnergySystem

Status = Literal["ok", "infeasible", "not_converged", "failed"]
Number = float | int | None


class Kpi(BaseModel):
    key: str
    label: str
    value: float | int | str | None
    unit: str = ""
    note: str = ""
    tone: Literal["neutral", "good", "warning", "critical"] = "neutral"


class Column(BaseModel):
    key: str
    label: str
    unit: str = ""
    limit: float | None = None
    """Values above this are marked."""


class Table(BaseModel):
    key: str
    title: str
    columns: list[Column]
    rows: list[dict[str, Any]]
    note: str = ""


class Trace(BaseModel):
    key: str
    label: str
    values: list[Any]
    style: Literal["line", "area", "bar", "step", "band_low", "band_high", "points", "limit"] = "line"
    stack: bool = False


class Chart(BaseModel):
    key: str
    title: str
    x_label: str
    x_unit: str = ""
    x: list[Any]
    y_label: str
    y_unit: str = ""
    traces: list[Trace]
    limits: list[dict[str, Any]] = Field(default_factory=list)
    note: str = ""


class Check(BaseModel):
    key: str
    label: str
    status: Literal["pass", "warning", "fail", "info"]
    detail: str = ""
    value: float | None = None
    limit: float | None = None


class Engine(BaseModel):
    name: str
    version: str = ""
    method: str = ""


class StudyResult(BaseModel):
    study: str = ""
    title: str = ""
    status: Status = "ok"
    engine: Engine
    summary: str
    kpis: list[Kpi] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    charts: list[Chart] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    """Structured values for the map, the single-line diagram and other studies, by component identifier."""
    # Filled by the runner.
    inputs: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["simulation"] = "simulation"
    synthetic: bool = False
    model_digest: str | None = None
    started_at: datetime | None = None
    seconds: float = 0.0
    software: dict[str, str] = Field(default_factory=dict)

    def kpi(self, key: str) -> Any:
        for k in self.kpis:
            if k.key == key:
                return k.value
        raise KeyError(key)

    def table(self, key: str) -> list[dict[str, Any]]:
        for t in self.tables:
            if t.key == key:
                return t.rows
        raise KeyError(key)

    @property
    def verdict(self) -> Literal["pass", "warning", "fail"]:
        states = {c.status for c in self.checks}
        return "fail" if self.status != "ok" or "fail" in states else "warning" if "warning" in states else "pass"


class StudyInput(Strict):
    """Base of all study inputs."""


class NoInput(StudyInput):
    pass


class StudyError(ValueError):
    """The study cannot start with this model or these inputs."""


@dataclass
class Context:
    open_model: EnergySystem | None = None
    """For a look at the open model that leaves the result independent of it."""
    basis: EnergySystem | None = None
    """The system the result rests on. The record names it, and a synthetic one makes the result synthetic."""

    @property
    def system(self) -> EnergySystem | None:
        return self.uses(self.open_model)

    @property
    def model(self) -> EnergySystem:
        if self.system is None:
            raise StudyError("This study needs an energy-system model")
        return self.system

    def uses(self, system: EnergySystem | None) -> EnergySystem | None:
        self.basis = system
        return system


Runner = Callable[[Context, Any], StudyResult]


@dataclass(frozen=True)
class Study:
    id: str
    module: str
    agent: str
    title: str
    description: str
    input: type[StudyInput]
    run: Runner
    needs_model: bool
    patterns: tuple[str, ...] = ()
    """Regular expressions that point at this study in an instruction. A longer match counts more."""
    long: bool = False
    """True when it can take more than a few seconds and should be queued."""
    examples: tuple[str, ...] = ()

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id, "module": self.module, "agent": self.agent, "title": self.title, "description": self.description,
            "needs_model": self.needs_model, "long": self.long, "examples": list(self.examples),
            "input_schema": self.input.model_json_schema(),
        }  # fmt: skip


REGISTRY: dict[str, Study] = {}


def study(
    id: str,
    title: str,
    *,
    agent: str,
    input: type[StudyInput] = NoInput,
    needs_model: bool = False,
    patterns: tuple[str, ...] = (),
    long: bool = False,
    examples: tuple[str, ...] = (),
) -> Callable[[Runner], Runner]:
    def register(fn: Runner) -> Runner:
        if id in REGISTRY:
            raise RuntimeError(f"Study '{id}' is registered twice")
        REGISTRY[id] = Study(
            id,
            id.split(".")[0],
            agent,
            title,
            " ".join((fn.__doc__ or "").split()),
            input,
            fn,
            needs_model,
            patterns,
            long,
            examples,
        )
        return fn

    return register


def get_study(id_: str) -> Study:
    load_engines()
    if id_ not in REGISTRY:
        raise StudyError(f"There is no study '{id_}'")
    return REGISTRY[id_]


_loaded = False


def load_engines() -> dict[str, Study]:
    """Import every engine package so that its studies are registered."""
    global _loaded
    if not _loaded:
        import importlib
        import pkgutil

        import genii_energy.engines as engines

        for info in pkgutil.walk_packages(engines.__path__, engines.__name__ + "."):
            importlib.import_module(info.name)
        _loaded = True
    return REGISTRY


def version_of(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return ""


def engine(name: str, method: str, package: str | None = None) -> Engine:
    return Engine(name=name, version=version_of(package) if package else __version__, method=method)


def run_study(
    id_: str, inputs: dict[str, Any] | StudyInput | None = None, system: EnergySystem | None = None
) -> StudyResult:
    """Run a study. Input errors raise StudyError; numerical trouble is a result with a status."""
    s = get_study(id_)
    if isinstance(inputs, StudyInput):
        params = inputs
    else:
        try:
            params = s.input.model_validate(inputs or {})
        except ValidationError as e:
            raise StudyError(
                "; ".join(f"{'.'.join(map(str, x['loc'])) or 'input'}: {x['msg']}" for x in e.errors())
            ) from None
    if s.needs_model and (system is None or not system.components):
        raise StudyError(f"{s.title} needs an energy-system model with components")
    if system is not None and s.needs_model:
        from genii_energy.model.validation import validate

        errors = [f.message for f in validate(system) if f.level == "error"]
        if errors:
            raise StudyError("The model has errors: " + "; ".join(errors))
    started, clock = datetime.now(UTC), time.perf_counter()
    context = Context(system)
    result = s.run(context, params)
    result.seconds = round(time.perf_counter() - clock, 3)
    result.started_at = started
    result.study, result.title = s.id, result.title or s.title
    result.inputs = params.model_dump(mode="json")
    generated = any(re.search(r"\bsynthetic\b", x, re.I) for x in (*result.assumptions, *result.warnings))
    result.synthetic = generated or bool(context.basis and context.basis.synthetic)
    result.model_digest = context.basis.digest() if context.basis else None
    result.software = {
        "genii-energy": __version__,
        "python": platform.python_version(),
        result.engine.name: result.engine.version,
    }
    from genii_energy.studies.validate import validate_result

    result.checks.extend(validate_result(result))
    return clean(result)


def clean(result: StudyResult) -> StudyResult:
    """Plain Python values, rounded to a precision that keeps the meaning and makes the record small."""

    def fix(v: Any) -> Any:
        if isinstance(v, dict):
            return {str(k): fix(x) for k, x in v.items()}
        if isinstance(v, list | tuple | np.ndarray):
            return [fix(x) for x in v]
        if isinstance(v, np.generic):
            v = v.item()
        if isinstance(v, float):
            return None if not math.isfinite(v) else 0.0 if abs(v) < 1e-9 else float(f"{v:.7g}")
        return v

    return StudyResult.model_validate(fix(result.model_dump()))


# --- Small helpers for engines ---------------------------------------------------------------------------------------


@dataclass
class Checks:
    items: list[Check] = field(default_factory=list)

    def limit(
        self,
        key: str,
        label: str,
        value: float,
        limit: float,
        unit: str = "",
        *,
        warn: float | None = None,
        detail: str = "",
    ) -> None:
        """Pass when value <= limit; warn from `warn` upwards."""
        state: Literal["pass", "warning", "fail"] = (
            "fail" if value > limit * (1 + 1e-9) else "warning" if warn is not None and value > warn else "pass"
        )
        self.items.append(
            Check(
                key=key,
                label=label,
                status=state,
                value=value,
                limit=limit,
                detail=detail
                or f"{fmt(value)} {unit} against a limit of {fmt(limit)} {unit}".replace("  ", " ").strip(),
            )
        )

    def add(
        self,
        key: str,
        label: str,
        ok: bool | None,
        detail: str = "",
        *,
        bad: Literal["warning", "fail"] = "fail",
        value: float | None = None,
    ) -> None:
        state: Any = "info" if ok is None else "pass" if ok else bad
        self.items.append(Check(key=key, label=label, status=state, detail=detail, value=value))


def fmt(value: float | None, digits: int = 3) -> str:
    """A number for a sentence: thousands separators, about three significant digits, no trailing zeros."""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "–"
    a = abs(value)
    if a < 1e-9:
        return "0"
    if a >= 1000:
        return f"{value:,.0f}"
    decimals = max(0, digits - 1 - math.floor(math.log10(a)))
    text = f"{value:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def gbp(value: float | None, digits: int = 3) -> str:
    """An amount of pounds for a sentence, with the sign before the currency."""
    return f"−£{fmt(-value, digits)}" if value is not None and value < 0 else f"£{fmt(value, digits)}"


def low(label: str) -> str:
    """A label for the middle of a sentence. Acronyms keep their capitals: "Solar PV" gives "solar PV"."""
    return label if label[1:2].isupper() else label[:1].lower() + label[1:]


def count(n: int, one: str, many: str = "") -> str:
    """A number with its noun: "1 outage", "3 outages"."""
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def cols(*specs: tuple[Any, ...]) -> list[Column]:
    return [
        Column(key=s[0], label=s[1], unit=s[2] if len(s) > 2 else "", limit=s[3] if len(s) > 3 else None) for s in specs
    ]


def seq(values: Any) -> list[Any]:
    return np.asarray(values).tolist()

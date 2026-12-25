"""Stored scenarios: a system, changes to it, a study, and the values it gave. Anybody can repeat them."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from genii_energy.model.interchange import from_json
from genii_energy.model.system import ModelOperation
from genii_energy.studies.core import StudyResult, run_study
from genii_energy.templates import TEMPLATES, template


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    description: str = ""
    model: str | None = None
    """A reference system by name, or a model file next to the scenario."""
    operations: list[ModelOperation] = Field(default_factory=list)
    study: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, float] = Field(default_factory=dict)
    verdict: Literal["pass", "warning", "fail"] | None = None
    """What the checks of the study said when the values were recorded. A network that is not secure can be a scenario too."""
    tolerance: float = 1e-3
    """Largest relative difference from an expected value."""
    folder: Path = Field(Path("."), exclude=True)


@dataclass
class Row:
    label: str
    value: float
    expected: float
    unit: str
    ok: bool


def load(path: Path) -> Scenario:
    given = Scenario.model_validate(json.loads(path.read_text(encoding="utf-8")))
    given.folder = path.parent
    return given


def play(x: Scenario) -> tuple[StudyResult, list[Row]]:
    """Run the study on the changed system and set its values beside the expected ones."""
    system = None
    if x.model:
        system = template(x.model) if x.model in TEMPLATES else from_json((x.folder / x.model).read_text(encoding="utf-8"))
        if x.operations:
            system = system.apply(x.operations)
    result = run_study(x.study, x.inputs, system)
    rows = []
    for key, expected in x.expected.items():
        found = next((k for k in result.kpis if k.key == key), None)
        value = float(found.value) if found and isinstance(found.value, int | float) else math.nan
        ok = math.isclose(value, expected, rel_tol=x.tolerance, abs_tol=1e-6)
        rows.append(Row(found.label if found else key, value, expected, found.unit if found else "", ok))
    return result, rows

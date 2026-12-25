"""The Validation Agent's numerical checks. They run on every result, whatever produced it."""

from __future__ import annotations

import math
from typing import Any

from genii_energy.studies.core import Check, StudyResult

# Bounds that no correct result can cross, by unit.
_NON_NEGATIVE = {"MVA", "kVA", "km", "kg", "t", "tCO2e", "bar", "%_loading"}


def _numbers(value: Any) -> list[float]:
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, int | float):
        return [float(value)]
    if isinstance(value, dict):
        return [n for v in value.values() for n in _numbers(v)]
    if isinstance(value, list | tuple):
        return [n for v in value for n in _numbers(v)]
    if hasattr(value, "tolist"):
        return _numbers(value.tolist())
    return []


def validate_result(result: StudyResult) -> list[Check]:
    checks: list[Check] = []
    if result.status != "ok":
        return [
            Check(
                key="validation.status",
                label="Study finished",
                status="fail",
                detail=f"The study ended as '{result.status.replace('_', ' ')}'. It has no valid operating values",
            )
        ]
    values = _numbers([k.value for k in result.kpis]) + _numbers([t.rows for t in result.tables])
    traces = _numbers([tr.values for c in result.charts for tr in c.traces])
    bad = sum(not math.isfinite(v) for v in values + traces)
    checks.append(
        Check(
            key="validation.finite",
            label="All values are finite",
            status="fail" if bad else "pass",
            detail=f"{bad} values are not numbers" if bad else f"{len(values) + len(traces):,} values checked",
        )
    )

    uneven = [c.title for c in result.charts for tr in c.traces if len(tr.values) != len(c.x)]
    if uneven:
        checks.append(
            Check(
                key="validation.shape",
                label="Series match their axis",
                status="fail",
                detail=", ".join(sorted(set(uneven))),
            )
        )

    wrong: list[str] = []
    for k in result.kpis:
        if not isinstance(k.value, int | float) or isinstance(k.value, bool) or not math.isfinite(k.value):
            continue
        if k.unit in _NON_NEGATIVE and k.value < -1e-6 and "change" not in k.key:
            wrong.append(f"{k.label} is negative")
        if "efficiency" in k.label.lower() and k.unit == "%" and not 0 <= k.value <= 100:
            wrong.append(f"{k.label} is {k.value:.1f} %")
        if k.key.startswith("capacity_factor") and not -1e-9 <= k.value <= 100 + 1e-9:
            wrong.append(f"{k.label} is {k.value:.1f} %")
        if k.key in ("losses_mw", "loss_mw") and k.value < -1e-6:
            wrong.append("Losses are negative")
    checks.append(
        Check(
            key="validation.physical",
            label="Values are physically possible",
            status="fail" if wrong else "pass",
            detail="; ".join(wrong) if wrong else "Signs and ranges checked",
        )
    )
    missing_units = [k.label for k in result.kpis if isinstance(k.value, float) and not k.unit]
    if missing_units:
        checks.append(
            Check(
                key="validation.units",
                label="Every quantity states its unit",
                status="warning",
                detail=", ".join(missing_units),
            )
        )
    return checks

"""Benchmarks before and after a change, and what may be concluded from them."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from genii_code.core.models import ComponentManifest, ExecutionRecord
from genii_code.execution.builder import Builder

#: A change smaller than this is within the noise of a shared machine and is reported as "unchanged".
SIGNIFICANT = 0.05


@dataclass
class Measurement:
    seconds: dict[str, float]
    records: list[ExecutionRecord]
    error: str | None = None


def last_json(output: str) -> dict | None:
    """The last JSON object printed on a line of its own."""
    for line in reversed(output.splitlines()):
        if line.lstrip().startswith("{"):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
    return None


def measure(builder: Builder, component: ComponentManifest) -> Measurement:
    """Run the component's `bench` commands. Each must print {"benchmarks": [{"name", "seconds"}]}."""
    seconds: dict[str, float] = {}
    records = []
    for command in component.commands.get("bench", []):
        record = builder.execute(component, "bench", command)
        records.append(record)
        data = last_json(record.output) if record.ok else None
        if data is None or not isinstance(data.get("benchmarks"), list):
            return Measurement({}, records, "The benchmark did not finish." if not record.ok else "The benchmark printed no results.")
        seconds.update({str(b["name"]): float(b["seconds"]) for b in data["benchmarks"] if "name" in b and "seconds" in b})
    return Measurement(seconds, records)


def compare(before: dict[str, float], after: dict[str, float]) -> list[dict]:
    rows = []
    for name in sorted(set(before) | set(after)):
        a, b = before.get(name), after.get(name)
        if a is None or b is None:
            rows.append({"name": name, "before": a, "after": b, "speedup": None, "verdict": "new" if a is None else "removed"})
            continue
        change = (a - b) / a if a else 0.0
        verdict = "faster" if change > SIGNIFICANT else "slower" if change < -SIGNIFICANT else "unchanged"
        rows.append({"name": name, "before": a, "after": b, "speedup": a / b if b else None, "verdict": verdict})
    return rows


def readable(seconds: float) -> str:
    for limit, factor, unit in ((1, 1, "s"), (1e-3, 1e3, "ms"), (1e-6, 1e6, "µs")):
        if seconds >= limit:
            return f"{seconds * factor:.3g} {unit}"
    return f"{seconds * 1e9:.3g} ns"


def summary(rows: list[dict], target: str | None) -> str:
    row = next((r for r in rows if r["name"] == target), None) or next((r for r in rows if r["verdict"] == "faster"), None)
    if row is None or row["speedup"] is None:
        return "No benchmark became faster."
    name = re.sub(r"[_-]+", " ", row["name"])
    return f"{name}: {readable(row['before'])} before, {readable(row['after'])} after ({row['speedup']:.1f} times as fast)."

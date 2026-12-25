"""Pages of the documentation that are written from the code, so that they cannot say something else."""

from __future__ import annotations

import json
import os
import platform
import tempfile
import time
from pathlib import Path
from typing import Any

from genii_energy import __version__
from genii_energy.agents.core import AGENTS
from genii_energy.config import Settings
from genii_energy.connectors import CONNECTORS
from genii_energy.model.components import KINDS
from genii_energy.studies.core import StudyResult, load_engines, run_study
from genii_energy.templates import TEMPLATES, template

NOTE = "<!-- Written by `genii-energy reference`. Change the code, not this page. -->\n\n"
TIMED: tuple[tuple[str, dict[str, Any]], ...] = (
    ("grid.power_flow", {}), ("grid.contingency", {}), ("grid.short_circuit", {}), ("grid.transient_stability", {}), ("generation.dispatch", {"hours": 24}),
    ("balance.frequency_response", {}), ("demand.forecast", {"scope": "model"}), ("planning.hosting_capacity", {}), ("distribution.three_phase_flow", {}),
)  # fmt: skip


def _cell(v: Any) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def _table(head: tuple[str, ...], rows: list[tuple[Any, ...]]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(_cell, r)) + " |" for r in rows)]) + "\n"


def _type(s: dict[str, Any], defs: dict[str, Any]) -> str:
    if "$ref" in s:
        return _type(defs[s["$ref"].rsplit("/", 1)[1]], defs)
    if "anyOf" in s:
        return " or ".join(dict.fromkeys(_type(x, defs) for x in s["anyOf"] if x.get("type") != "null"))
    if "enum" in s:
        return ", ".join(f"`{x}`" for x in s["enum"][:12]) + (" …" if len(s["enum"]) > 12 else "")
    if s.get("type") == "array":
        return f"list of {_type(s.get('items', {}), defs) or 'values'}"
    low, high = s.get("minimum", s.get("exclusiveMinimum")), s.get("maximum", s.get("exclusiveMaximum"))
    span = f", {low:g} to {high:g}" if low is not None and high is not None else f", from {low:g}" if low is not None else f", to {high:g}" if high is not None else ""
    return {"string": "text", "boolean": "yes or no", "integer": "whole number"}.get(s.get("type", ""), s.get("type", "value")) + span


def _fields(schema: dict[str, Any]) -> list[tuple[Any, ...]]:
    defs, needed = schema.get("$defs", {}), set(schema.get("required", []))
    out = []
    for name, s in schema.get("properties", {}).items():
        base = "required" if name in needed else "" if s.get("default") in (None, "", [], {}) else f"`{json.dumps(s['default'], ensure_ascii=False)}`"
        out.append((f"`{name}`", s.get("title", ""), s.get("unit", ""), _type(s, defs), base))
    return out


def studies_page() -> str:
    studies = load_engines()
    out = [NOTE, f"# Studies\n\n{len(studies)} studies. Each is started from its page, in words, with `POST /api/runs` or with `genii-energy study <name>`.\nA study that needs a model runs on a stored version of it, and its record keeps the version's hash.\n"]
    for module in dict.fromkeys(s.module for s in studies.values()):
        out.append(f"\n## {module.capitalize()}\n")
        for s in (x for x in studies.values() if x.module == module):
            d = s.describe()
            out.append(f"\n### `{s.id}` {s.title}\n\n{s.description}\n\n{'Needs a model.' if s.needs_model else 'Runs on its own.'} Agent: {AGENTS[s.agent].title}.\n")
            if s.examples:
                out.append("\nIn words: " + "; ".join(f"“{x}”" for x in s.examples) + ".\n")
            if rows := _fields(d["input_schema"]):
                out.append("\n" + _table(("Input", "Meaning", "Unit", "Values", "Default"), rows))
    return "".join(out)


def components_page() -> str:
    out = [NOTE, "# Components\n\nA model is a set of these components. They are changed only by the operations `add`, `update` and `remove`.\n"]
    common = {"id", "kind", "name", "status", "location", "provenance", "assumed", "protection", "notes", "tags"}
    for kind, c in KINDS.items():
        rows = [r for r in _fields(c.model_json_schema()) if r[0].strip("`") not in common]
        out.append(f"\n## `{kind}`\n\n{' '.join((c.__doc__ or '').split())}\n\n" + _table(("Field", "Meaning", "Unit", "Values", "Default"), rows))
    out.append("\n## Reference systems\n\nAll synthetic.\n\n" + _table(("Name", "System", "Contents"), [(f"`{k}`", v[0], v[1]) for k, v in TEMPLATES.items()]))
    return "".join(out)


def settings_page() -> str:
    rows = []
    for name, f in Settings.model_fields.items():
        value = "" if f.is_required() or f.default_factory or f.default is None else "see `config.py`" if name == "anthropic_model" else f"`{f.default}`"
        rows.append((f"`GENII_ENERGY_{name.upper()}`", value, " ".join((f.description or "").split())))
    return f"{NOTE}# Settings\n\nRead from the environment or from a file `.env` in the folder where the program starts.\n\n" + _table(("Variable", "Default", "Meaning"), rows)


def connectors_page() -> str:
    how = {"none": "no key", "key": "key needed", "optional_key": "key optional"}
    rows = [(c.title, c.base or "files or address of your own", how[c.auth], ", ".join(f.title for f in c.feeds) or "–") for c in CONNECTORS.values()]
    return f"{NOTE}# Data sources\n\n" + _table(("Source", "Address", "Access", "Feeds"), rows)


def api_description() -> dict[str, Any]:
    from genii_energy.api.app import create_app

    with tempfile.TemporaryDirectory() as place:
        app = create_app(Settings(home=Path(place), language_model="off", database_url=None, _env_file=None))  # type: ignore[call-arg]
        try:
            return app.openapi()
        finally:
            app.state.db.engine.dispose()


def api_page() -> str:
    doc = api_description()
    groups: dict[str, list[tuple[Any, ...]]] = {}
    for path, methods in doc["paths"].items():
        for method, x in methods.items():
            text = (x.get("description") or x.get("summary") or "").split("\n\n")[0]
            groups.setdefault(path.split("/")[2], []).append((method.upper(), f"`{path}`", " ".join(text.split())))
    return f"{NOTE}# Endpoints\n\nThe running server has the same list with every field under `/api/docs`; `genii-energy openapi` prints it as OpenAPI.\n" + "".join(f"\n## {g.replace('-', ' ').capitalize()}\n\n" + _table(("", "Path", "Does"), rows) for g, rows in groups.items())


def pages() -> dict[str, str]:
    return {"studies.md": studies_page(), "components.md": components_page(), "settings.md": settings_page(), "data-sources.md": connectors_page(), "api.md": api_page()}


def benchmark_page(r: StudyResult) -> str:
    """The values against their references, then how long the main studies take here."""
    f = lambda v: f"{v:.6g}"  # noqa: E731
    out = [f"# Benchmarks\n\nWritten by `genii-energy benchmark --out`, version {__version__}. {r.summary.rsplit(', in', 1)[0]}.\n\nThe reference values and tolerances were written down before the comparison and are never adjusted to fit.\nAgreement shows that the engines are set up correctly. It says nothing about the data of another model.\n"]
    rows = r.table("values")
    for case in dict.fromkeys(x["case"] for x in rows):
        mine = [x for x in rows if x["case"] == case]
        sources = " ".join(dict.fromkeys(x["source"].rstrip(".") + "." for x in mine))
        out.append(f"\n## {case}\n\nEngine: {', '.join(dict.fromkeys(x['engine'] for x in mine))}. Reference: {sources}\n\n" + _table(("Quantity", "Unit", "Reference", "Computed", "Tolerance", ""), [(x["quantity"], x["unit"], f(x["reference"]), f(x["computed"]), f(x["tolerance"]), "met" if x["ok"] else "**not met**") for x in mine]))
    system, times = template("british_region"), []
    for name, inputs in TIMED:
        run_study(name, inputs, system)  # The first run compiles; what is measured is the second.
        clock = time.perf_counter()
        result = run_study(name, inputs, system)
        times.append((result.title, f"`{name}`", f"{time.perf_counter() - clock:.2f}"))
    out.append(f"\n## Time of the main studies\n\nOn the demonstration region with 60 components, second run, {os.cpu_count()} processors, Python {platform.python_version()}. One run each, so read them as an order of magnitude.\n\n" + _table(("Study", "Name", "Seconds"), times))
    return "".join(out)

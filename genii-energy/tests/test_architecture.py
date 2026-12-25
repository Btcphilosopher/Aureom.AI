"""The engines stand alone: the frontend, the database and the language layer depend on them, never the other way round."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "src" / "genii_energy"
INNER = ("engines", "model", "studies")
OUTER = ("api", "db", "jobs", "connectors", "nlp", "reports", "security", "cli", "demo", "config", "agents")


def imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("genii_energy."):
            out.add(node.module.split(".")[1])
        elif isinstance(node, ast.ImportFrom) and node.module == "genii_energy":
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.Import):
            out |= {a.name.split(".")[1] for a in node.names if a.name.startswith("genii_energy.")}
    return out


def test_engines_know_nothing_of_the_platform():
    for layer in INNER:
        for file in (ROOT / layer).rglob("*.py"):
            assert not imports(file) & set(OUTER), file


def test_the_language_layer_knows_nothing_of_the_platform():
    for file in (ROOT / "nlp").rglob("*.py"):
        assert not imports(file) & {"api", "db", "jobs", "connectors", "security", "config"}, file


def test_engines_do_not_reach_the_network():
    for layer in (*INNER, "nlp", "reports"):
        for file in (ROOT / layer).rglob("*.py"):
            text = file.read_text(encoding="utf-8")
            assert not any(f"import {m}" in text for m in ("httpx", "requests", "socket", "urllib.request")), file

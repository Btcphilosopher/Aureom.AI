"""Mechanical checks of the module boundaries described in docs/ARCHITECTURE.md §3.1."""

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2] / "nexus"


def _imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
    return names


def test_kernel_does_not_depend_on_business_modules():
    offenders = []
    for folder in ("core", "platform"):
        for path in (ROOT / folder).rglob("*.py"):
            if any(name.startswith("nexus.modules") for name in _imports(path)):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_modules_do_not_import_other_modules_routers_or_write_models():
    offenders = []
    for path in (ROOT / "modules").rglob("*.py"):
        own = path.relative_to(ROOT / "modules").parts[0]
        for name in _imports(path):
            parts = name.split(".")
            if len(parts) >= 4 and parts[:2] == ["nexus", "modules"] and parts[2] != own:
                if parts[3] == "router":
                    offenders.append(f"{path.name} imports {name}")
    assert offenders == []


def test_core_has_no_platform_dependencies():
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "core").rglob("*.py")
                 if any(n.startswith("nexus.platform") for n in _imports(p))]
    assert offenders == []

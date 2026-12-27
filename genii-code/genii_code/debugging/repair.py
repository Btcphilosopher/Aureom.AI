"""Corrections that follow mechanically from a tool's own output, without a language model.

Each fix is proposed as an ordinary change set, applied under the same rules as any other change, and
counts as a fix only after the tests have run again.
"""

from __future__ import annotations

import re
import sys

from genii_code.core.models import ChangeSet, ComponentManifest, Diagnostic, FileChange, Phase
from genii_code.project.project import Project

#: Import names that differ from the package to install.
PACKAGES = {"yaml": "pyyaml", "cv2": "opencv-python", "PIL": "pillow", "sklearn": "scikit-learn", "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "dotenv": "python-dotenv",
            "psycopg2": "psycopg2-binary", "serial": "pyserial", "jwt": "pyjwt", "attr": "attrs"}  # fmt: skip
#: Installed without asking only when they are this well known; a misspelt import must not install a stranger's package.
WELL_KNOWN = {"numpy", "scipy", "pandas", "matplotlib", "requests", "httpx", "pydantic", "sqlalchemy", "fastapi", "flask", "django", "click", "typer", "rich", "jinja2", "pytest", "polars",
              "uvicorn", "aiohttp", "redis", "boto3", "networkx", "sympy", "tqdm", *PACKAGES.values()}  # fmt: skip


def propose(project: Project, component: ComponentManifest, diagnostics: list[Diagnostic]) -> ChangeSet | None:
    """A mechanical fix for the first diagnostic that has one."""
    for finder in (_missing_python_package, _tool_fixes):
        changes = finder(project, component, diagnostics)
        if changes and changes.changes:
            return changes
    return None


def _missing_python_package(project: Project, component: ComponentManifest, diagnostics: list[Diagnostic]) -> ChangeSet | None:
    path = f"{component.path}/pyproject.toml"
    if component.language != "python" or not project.workspace.exists(path):
        return None
    for item in diagnostics:
        text = "\n".join([item.message, *map(str, item.frames)])
        m = re.search(r"No module named '(?P<name>[\w]+)", text)
        if not m or m["name"] in sys.stdlib_module_names:
            continue
        package = PACKAGES.get(m["name"], m["name"].replace("_", "-"))
        content = project.workspace.read(path)
        section = re.search(r"^dependencies\s*=\s*\[(?P<body>.*?)\]", content, re.M | re.S)
        if package not in WELL_KNOWN or not section or re.search(rf"[\"']{re.escape(package)}\b", content):
            continue
        body = section["body"].rstrip().rstrip(",")
        joined = f"{body},\n  \"{package}\",\n" if body.strip() else f'\n  "{package}",\n'
        updated = content[: section.start("body")] + joined + content[section.end("body") :]
        change = FileChange(path=path, action="modify", content=updated, base_sha=project.workspace.sha(path), agent=component.agent, reason=f"{m['name']} is imported but not declared")
        return ChangeSet(summary=f"Declare the dependency {package}", changes=[change])
    return None


def _tool_fixes(project: Project, component: ComponentManifest, diagnostics: list[Diagnostic]) -> ChangeSet | None:
    """Fixes the compiler itself marks as safe to apply (`cargo fix`), computed in a scratch copy."""
    if component.language != "rust" or not any(d.tool == "rustc" for d in diagnostics):
        return None
    import shutil
    import tempfile
    from pathlib import Path

    from genii_code.execution.sandbox import Sandbox
    from genii_code.project.workspace import Workspace

    with tempfile.TemporaryDirectory(prefix="genii-fix-") as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(project.repo, copy, ignore=shutil.ignore_patterns(".git", "target", "node_modules", "build"), symlinks=True)
        fixed_files = Workspace(copy)
        sandbox = Sandbox(copy, project.cache, project.settings)
        sandbox.run(f"cargo fix --offline --allow-no-vcs --broken-code --lib --tests --manifest-path {component.path}/Cargo.toml", phase=Phase.LINT)
        changes = []
        for path in project.workspace.files(f"{component.path}/"):
            fixed = fixed_files.read(path) if path.endswith(".rs") and fixed_files.exists(path) else None
            if fixed is not None and fixed != project.workspace.read(path):
                changes.append(FileChange(path=path, action="modify", content=fixed, base_sha=project.workspace.sha(path), agent=component.agent, reason="correction suggested by rustc"))
        return ChangeSet(summary="Apply the corrections rustc suggests", changes=changes)

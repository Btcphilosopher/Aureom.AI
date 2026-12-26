"""Exact versions of the packages a build used, read from lock files and environments."""

from __future__ import annotations

import json
import re
import tomllib

from genii_code.core.models import ComponentManifest, Phase
from genii_code.project.project import Project


def resolved(project: Project) -> dict[str, list[str]]:
    found = {c.name: _component(project, c) for c in project.manifest.components}
    return {name: sorted(set(items)) for name, items in found.items() if items}


def _component(project: Project, component: ComponentManifest) -> list[str]:
    workspace, path = project.workspace, component.path
    if component.language == "python":
        record = project.sandbox.run("python -m pip list --format=freeze --exclude-editable", phase=Phase.PROBE)
        return [line.strip() for line in record.output.splitlines() if re.fullmatch(r"[A-Za-z0-9._-]+==\S+", line.strip()) and not line.startswith("pip==")] if record.ok else []
    if component.language == "rust" and workspace.exists(f"{path}/Cargo.lock"):
        packages = tomllib.loads(workspace.read(f"{path}/Cargo.lock")).get("package", [])
        return [f"{p['name']}=={p['version']}" for p in packages if "source" in p]
    if component.language in ("javascript", "typescript") and workspace.exists(f"{path}/package-lock.json"):
        packages = json.loads(workspace.read(f"{path}/package-lock.json")).get("packages", {})
        return [f"{name.split('node_modules/')[-1]}=={p['version']}" for name, p in packages.items() if name and "version" in p]
    if component.language in ("kotlin", "java") and workspace.exists(f"{path}/build.gradle.kts"):
        # Declared versions; Gradle resolves the transitive ones.
        text = workspace.read(f"{path}/build.gradle.kts")
        items = [f"{m[1]}:{m[2]}=={m[3]}" for m in re.finditer(r"\"([\w.-]+):([\w.-]+):([\w.-]+)\"", text)]
        return items + [f"{m[1]}=={m[2]}" for m in re.finditer(r"(?:id|kotlin)\(\"([\w.-]+)\"\) version \"([\w.-]+)\"", text)]
    if component.language == "go" and workspace.exists(f"{path}/go.mod"):
        return [f"{m[1]}=={m[2]}" for m in re.finditer(r"^\s*(?:require )?([\w./-]+\.[\w./-]+) (v\S+)", workspace.read(f"{path}/go.mod"), re.M)]
    if component.language == "r" and workspace.exists(f"{path}/DESCRIPTION"):
        names = re.findall(r"[A-Za-z][\w.]+", " ".join(re.findall(r"(?:Imports|Suggests):((?:.|\n )*)", workspace.read(f"{path}/DESCRIPTION"))))
        code = "; ".join(f'if (requireNamespace("{n}", quietly = TRUE)) cat("{n}==", as.character(packageVersion("{n}")), "\\n", sep = "")' for n in names if n != "R")
        record = project.sandbox.run(f"Rscript -e '{code}'", phase=Phase.PROBE) if code else None
        return [line for line in record.output.splitlines() if "==" in line] if record and record.ok else []
    return []


_PURL = {"python": "pypi", "rust": "cargo", "javascript": "npm", "typescript": "npm", "kotlin": "maven", "java": "maven", "go": "golang", "r": "cran"}


def sbom(project: Project) -> dict:
    """CycloneDX 1.5 bill of materials from the versions recorded in the manifest."""
    manifest = project.manifest
    components = []
    for item in manifest.components:
        for entry in manifest.dependencies.get(item.name, []):
            name, _, version = entry.partition("==")
            kind = _PURL.get(item.language, "generic")
            identifier = f"pkg:{kind}/{name.replace(':', '/')}@{version}"
            components.append({"type": "library", "name": name, "version": version, "purl": identifier, "bom-ref": f"{item.name}:{identifier}", "properties": [{"name": "genii:component", "value": item.name}]})
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
        "metadata": {"component": {"type": "application", "name": manifest.name, "bom-ref": manifest.name}, "tools": {"components": [{"type": "application", "name": "GENII CODE"}]}},
        "components": components,
    }  # fmt: skip

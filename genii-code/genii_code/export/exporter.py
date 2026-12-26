"""Exports a complete repository and, on request, proves that the export builds on its own."""

from __future__ import annotations

import json
import re
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

from genii_code.core.models import Model, now, sha256
from genii_code.execution.builder import Builder
from genii_code.execution.toolchains import BY_ID
from genii_code.project.dependencies import sbom
from genii_code.project.project import Project, ProjectError
from genii_code.security.scan import scan_files

FORMATS = ("zip", "bundle")


class Export(Model):
    path: str
    format: str
    files: int
    size: int
    sha256: str
    #: Files left out, with the reason.
    excluded: dict[str, str]
    warnings: list[str] = []
    rebuild: dict | None = None


def instructions(project: Project) -> str:
    """How to build the export on a machine without GENII CODE."""
    manifest = project.manifest
    lines = [f"# Building {manifest.title}", "", "Written by GENII CODE at export from `genii.json`. Run the commands from the project root, components in this order.", "", "## Tools", "", "| Tool | Version used |", "|---|---|"]
    lines += [f"| {tool} | {version} |" for tool, version in sorted(manifest.toolchains.items())] or ["| (not recorded, the project was never built here) | |"]
    from genii_code.execution.builder import order

    for component in order(manifest):
        lines += ["", f"## {component.name} ({BY_ID[component.language].name if component.language in BY_ID else component.language})", ""]
        for phase in ("resolve", "compile", "generate", "test"):
            for command in component.commands.get(phase, []):
                lines += [f"{phase.capitalize()}:", "", "```bash", command, "```", ""]
        if packages := manifest.dependencies.get(component.name):
            lines += [f"<details><summary>{len(packages)} packages with exact versions</summary>", "", *[f"- {p}" for p in packages], "", "</details>"]
    lines += ["", "Python commands expect an active virtual environment. `python -m venv .venv && . .venv/bin/activate` creates one."]
    return "\n".join(lines) + "\n"


def export(project: Project, destination: Path, format: str = "zip") -> Export:
    """Write the archive. Credentials are never exported."""
    if format not in FORMATS:
        raise ProjectError(f"Unknown format: {format}. Use {' or '.join(FORMATS)}.")
    destination.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9-]", "-", project.slug)
    if format == "bundle":
        if project.git.head() is None:
            raise ProjectError("A git bundle contains commits, and this project has none yet. Commit first, or export a ZIP file.")
        target = destination / f"{slug}.bundle"
        project.git.run("bundle", "create", str(target.resolve()), "--branches", "--tags")
        project.git.run("bundle", "verify", str(target.resolve()))
        left_out = {s.path: "not committed" for s in project.git.status()}
        return Export(path=str(target), format=format, files=len(project.git.run("ls-files").splitlines()), size=target.stat().st_size, sha256=sha256(target.read_bytes()), excluded=left_out)
    target = destination / f"{slug}.zip"
    excluded: dict[str, str] = {}
    entries: dict[str, bytes] = {}
    ignored = set(project.git.run("ls-files", "--others", "--ignored", "--exclude-standard", "-z").split("\0"))
    for path in project.workspace.files():
        if project.workspace.is_secret(path):
            excluded[path] = "may contain credentials"
        elif path in ignored:
            excluded[path] = "ignored by .gitignore"
        else:
            entries[path] = project.workspace.resolve(path).read_bytes()
    findings = [f for f in scan_files(project.workspace) if f.severity == "critical" and f.path in entries]
    entries["BUILD.md"] = instructions(project).encode()
    entries["sbom.cdx.json"] = (json.dumps(sbom(project), indent=2) + "\n").encode()
    entries["CHECKSUMS.sha256"] = "".join(f"{sha256(data)}  {path}\n" for path, data in sorted(entries.items())).encode()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in sorted(entries.items()):
            info = zipfile.ZipInfo(f"{slug}/{path}", date_time=(1980, 1, 1, 0, 0, 0))  # the same sources give the same archive
            source = project.repo / path
            executable = source.is_file() and source.stat().st_mode & 0o100
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    warnings = [f"{f.path}:{f.line}: {f.title}" for f in findings]
    return Export(path=str(target), format=format, files=len(entries), size=target.stat().st_size, sha256=sha256(target.read_bytes()), excluded=excluded, warnings=warnings)


def rebuild(archive: Path, project: Project, emit: Callable[..., None], cancelled=None) -> dict:
    """Unpack the archive into an empty directory with empty caches, build it and run every test."""
    with tempfile.TemporaryDirectory(prefix="genii-rebuild-") as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(archive) as opened:
            for info in opened.infolist():
                target = (root / "unpacked" / info.filename).resolve()
                if not target.is_relative_to((root / "unpacked").resolve()):
                    raise ProjectError("The archive contains a path outside its directory.")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(opened.read(info))
                target.chmod((info.external_attr >> 16) & 0o777 or 0o644)
        repo = root / "unpacked" / project.slug
        for line in (repo / "CHECKSUMS.sha256").read_text().splitlines():
            digest, _, path = line.partition("  ")
            if sha256((repo / path).read_bytes()) != digest:
                raise ProjectError(f"{path} does not match its checksum.")
        copy = Project.__new__(Project)
        copy.slug, copy.settings, copy.path, copy.repo, copy.cache = project.slug, project.settings, root, repo, root / "cache"
        copy.cache.mkdir()
        copy.workspace = type(project.workspace)(repo)
        copy.sandbox = type(project.sandbox)(repo, copy.cache, project.settings)
        result = Builder(copy, emit, cancelled).run()
        return {"at": now(), **result.view()}

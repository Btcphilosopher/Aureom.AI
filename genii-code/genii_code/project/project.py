"""One project: its repository, cache, sandbox, manifest and memory.

    <home>/projects/<slug>/repo     the git repository, complete without GENII CODE
    <home>/projects/<slug>/cache    virtual environment, package caches, logs

The repository carries two files of GENII CODE's own: `genii.json` says how to build and test every
component, and `.genii/project.json` is the project's memory.
"""

from __future__ import annotations

import json
import shutil

from pydantic import Field, ValidationError

from genii_code.config import Settings
from genii_code.core.models import ComponentManifest, Manifest, Model, Specification, sha256
from genii_code.execution.sandbox import Sandbox
from genii_code.project.workspace import Workspace
from genii_code.version_control.git import Git

MANIFEST = "genii.json"
MEMORY = ".genii/project.json"


class HistoryEntry(Model):
    at: str
    job: str
    instruction: str
    outcome: str
    tests: dict[str, dict[str, int]] = Field(default_factory=dict)


class Memory(Model):
    """What a person or an agent needs to know to continue the work."""

    specification: Specification | None = None
    #: Decisions with their reasons, newest last.
    decisions: list[str] = Field(default_factory=list)
    outstanding: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    history: list[HistoryEntry] = Field(default_factory=list)


class ProjectError(RuntimeError):
    pass


class Project:
    def __init__(self, slug: str, settings: Settings) -> None:
        self.slug, self.settings = slug, settings
        self.path = settings.projects_dir / slug
        self.repo, self.cache = self.path / "repo", self.path / "cache"
        if not self.repo.is_dir():
            raise ProjectError(f"No such project: {slug}")
        self.workspace = Workspace(self.repo)
        self.git = Git(self.repo)
        self.sandbox = Sandbox(self.repo, self.cache, settings)

    @classmethod
    def create(cls, slug: str, settings: Settings) -> Project:
        path = settings.projects_dir / slug
        if path.exists():
            raise ProjectError(f"A project named {slug} already exists.")
        (path / "repo").mkdir(parents=True)
        (path / "cache").mkdir()
        project = cls(slug, settings)
        project.git.init()
        return project

    def remove(self) -> None:
        shutil.rmtree(self.path)

    # ------------------------------------------------------------------ manifest

    @property
    def manifest(self) -> Manifest:
        try:
            return Manifest.model_validate_json(self.workspace.read(MANIFEST))
        except ValidationError as exc:
            raise ProjectError(f"{MANIFEST} is not valid: {exc.errors()[0]['msg']} at {'.'.join(map(str, exc.errors()[0]['loc']))}") from exc
        except ValueError:
            return Manifest(name=self.slug, title=self.slug)

    def write_manifest(self, manifest: Manifest) -> None:
        (self.repo / MANIFEST).write_text(manifest_text(manifest), encoding="utf-8")

    def component(self, name: str) -> ComponentManifest:
        found = next((c for c in self.manifest.components if c.name == name), None)
        if found is None:
            raise ProjectError(f"No component named {name}")
        return found

    def component_of(self, path: str) -> ComponentManifest | None:
        return next((c for c in sorted(self.manifest.components, key=lambda c: -len(c.path)) if path.startswith(f"{c.path}/") or c.path == "."), None)

    def fingerprint(self, component: ComponentManifest, manifest: Manifest | None = None) -> str:
        """Identifies the exact sources a component's build and tests depend on, including those of its dependencies."""
        by_name = {c.name: c for c in (manifest or self.manifest).components}
        seen: dict[str, str] = {}

        def visit(item: ComponentManifest) -> None:
            if item.name in seen:
                return
            seen[item.name] = self.workspace.tree_hash(item.path)
            for name in item.depends_on:
                if name in by_name:
                    visit(by_name[name])

        visit(component)
        return sha256(json.dumps([sorted(seen.items()), component.commands], sort_keys=True))[:20]

    # ------------------------------------------------------------------ memory

    @property
    def memory(self) -> Memory:
        path = self.repo / MEMORY
        if not path.is_file():
            return Memory()
        try:
            return Memory.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as exc:
            raise ProjectError(f"{MEMORY} is not valid: {exc.errors()[0]['msg']}") from exc

    def write_memory(self, memory: Memory) -> None:
        path = self.repo / MEMORY
        path.parent.mkdir(exist_ok=True)
        memory.history = memory.history[-200:]
        path.write_text(memory.model_dump_json(indent=2) + "\n", encoding="utf-8")


def manifest_text(manifest: Manifest) -> str:
    return manifest.model_dump_json(indent=2, exclude_none=True) + "\n"

"""Blueprints: complete, authored implementations that GENII CODE can configure and extend.

A blueprint is real source code written and tested in advance, not something produced on demand. It is
the engine that works without a language model, and a specification built from one says so. Requests a
blueprint does not cover are passed on as gaps; they are never papered over.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from genii_code.core.models import ComponentManifest, ComponentSpec, Manifest, Requirement, RequirementStatus, Specification, sha256
from genii_code.execution.toolchains import BY_ID
from genii_code.generation.render import render_tree
from genii_code.nlp.parser import Parsed, slugify, title_from


@dataclass
class Amendment:
    """The effect of a follow-up instruction on a project's specification."""

    spec: Specification
    summary: str
    #: The measurement that must improve, for changes made to gain speed: (component, benchmark name).
    benchmark: tuple[str, str] | None = None
    #: Parts of the instruction this blueprint does not cover.
    gaps: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Feature:
    id: str
    text: str
    #: How people ask for it.
    pattern: str
    #: "component:fragment" of the tests that prove it.
    tests: tuple[str, ...] = ()


class Blueprint:
    id: str
    title: str
    version = "1.0.0"
    root: Path

    def score(self, parsed: Parsed) -> float:
        """How well this blueprint fits a request for a new project, from 0 to 1."""
        raise NotImplementedError

    def specify(self, parsed: Parsed) -> Specification:
        raise NotImplementedError

    def amend(self, spec: Specification, parsed: Parsed) -> Amendment | None:
        """Extend a project made from this blueprint, or None when it has nothing to offer."""
        return None

    def render(self, spec: Specification) -> dict[str, str]:
        raise NotImplementedError

    def manifest(self, spec: Specification) -> Manifest:
        raise NotImplementedError

    def owner(self, path: str, manifest: Manifest) -> str:
        """The agent responsible for a file."""
        if path.endswith(".md"):
            return "documentation"
        component = next((c for c in manifest.components if path.startswith(f"{c.path}/")), None)
        if component is None:
            return "architect"
        return "testing" if re.search(r"(^|/)(tests?|testthat)/", path[len(component.path) :]) else component.agent

    @cached_property
    def fingerprint(self) -> str:
        """Changes whenever any template changes, so stored projects know which edition they came from."""
        files = sorted(p for p in self.root.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        return sha256("\0".join(f"{p.relative_to(self.root)}\0{sha256(p.read_bytes())}" for p in files))[:12]

    def describe(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "version": self.version, "fingerprint": self.fingerprint}


def base_specification(parsed: Parsed, blueprint: Blueprint, title: str | None = None) -> Specification:
    title = title or title_from(parsed)
    return Specification(
        title=title, slug=slugify(title), objective=parsed.text, application_type=parsed.application_type, languages=parsed.languages,
        locales=parsed.locales, databases=parsed.databases, blueprint=blueprint.id,
    )  # fmt: skip


def requirements_from(features: list[Feature], chosen: list[str], items: list[str], start: int = 1) -> tuple[list[Requirement], list[str]]:
    """One requirement per chosen feature, and the requested items that no feature covers."""
    requirements = [
        Requirement(id=f"R{start + i}", text=f.text, feature=f.id, tests=list(f.tests))
        for i, f in enumerate(f for f in features if f.id in chosen)
    ]  # fmt: skip
    unmatched = [item for item in items if not any(re.search(f.pattern, item, re.I) for f in features)]
    return requirements, unmatched


def gap(number: int, text: str, note: str) -> Requirement:
    return Requirement(id=f"R{number}", text=text, status=RequirementStatus.NOT_IMPLEMENTED, note=note)


def next_number(spec: Specification) -> int:
    return 1 + max((int(r.id[1:]) for r in spec.requirements if r.id[1:].isdigit()), default=0)


def overlay(root: Path, params: dict[str, Any], layers: list[str]) -> dict[str, str]:
    files = render_tree(root / "files", params)
    for layer in layers:
        if (root / "overlays" / layer).is_dir():
            files.update(render_tree(root / "overlays" / layer, params))
    return files


def component(language: str, path: str, name: str, role: str, *, depends_on: tuple[str, ...] = (), interface: dict[str, str] | None = None, verifies: tuple[str, ...] = (), **commands: list[str] | None) -> ComponentManifest:
    """A component with the toolchain's standard commands, plus the ones given here. None removes a command."""
    made = BY_ID[language].component(path, name=name, role=role)
    made.commands = {k: v for k, v in {**made.commands, **commands}.items() if v}
    made.depends_on = list(depends_on)
    made.interface = interface or {}
    made.verifies = list(verifies)
    return made


def component_specs(manifest: Manifest) -> list[ComponentSpec]:
    return [ComponentSpec(name=c.name, role=c.role, language=c.language, path=c.path, agent=c.agent) for c in manifest.components]

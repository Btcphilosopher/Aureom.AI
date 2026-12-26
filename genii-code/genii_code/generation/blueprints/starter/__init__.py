"""A buildable, tested skeleton in any integrated language.

Used when nothing else covers a request: the skeleton is real and green, and every requirement stays
marked `not_implemented` until somebody, or an agent, implements it.
"""

from __future__ import annotations

from pathlib import Path

from genii_code.core.models import Intent, Manifest, Requirement, RequirementStatus, Specification
from genii_code.execution.toolchains import BY_ID, starter_files
from genii_code.generation.blueprints.base import Amendment, Blueprint, base_specification, component_specs, gap, next_number
from genii_code.nlp.parser import Parsed

DEFAULTS = {"website": ["typescript"], "hardware": ["systemverilog"], "database": ["sql"], "mobile": ["kotlin"]}
NAMES = {"backend": "backend", "dashboard": "dashboard", "compute": "engine", "processing": "kernel", "database": "database", "statistics": "statistics", "mobile": "app"}


class Starter(Blueprint):
    id = "starter"
    title = "Starter project"
    root = Path(__file__).parent

    def score(self, parsed: Parsed) -> float:
        return 0.0

    def specify(self, parsed: Parsed) -> Specification:
        spec = base_specification(parsed, self)
        note = "No built-in blueprint covers this. Configure a model, or implement it in the editor."
        texts = parsed.items or [parsed.subject or parsed.text]
        spec.requirements = [gap(i + 1, text, note) for i, text in enumerate(texts)]
        for constraint in parsed.constraints:
            spec.requirements.append(Requirement(id=f"R{next_number(spec)}", text=constraint, kind="constraint", status=RequirementStatus.NOT_IMPLEMENTED, note=note))
        languages = list(parsed.languages)
        if not languages:
            languages = DEFAULTS.get(parsed.application_type, ["python"])
            spec.assumptions.append(f"No language was named, so the skeleton uses {BY_ID[languages[0]].name}.")
        usable = [language for language in languages if language in BY_ID and BY_ID[language].integrated]
        for language in languages:
            if language not in usable:
                spec.requirements.append(gap(next_number(spec), f"Use {language}", f"GENII CODE has no build integration for {language}."))
        if not usable:
            usable = ["python"]
            spec.assumptions.append("None of the named languages can be built here, so the skeleton is in Python.")
        by_language = {language: role for role, language in parsed.roles.items()}
        spec.parameters = {"parts": [{"language": language, "path": NAMES.get(by_language.get(language, ""), language)} for language in usable]}
        self._finish(spec)
        return spec

    def amend(self, spec: Specification, parsed: Parsed) -> Amendment | None:
        """Add a component in a further language."""
        have = {p["language"] for p in spec.parameters["parts"]}
        new = [language for language in parsed.languages if language not in have and language in BY_ID and BY_ID[language].integrated]
        if parsed.intent not in {Intent.ADD_FEATURE, Intent.CREATE_PROJECT} or not new:
            return None
        changed = spec.model_copy(deep=True)
        changed.version += 1
        changed.parameters["parts"] += [{"language": language, "path": language} for language in new]
        text = parsed.subject or parsed.text
        changed.requirements.append(gap(next_number(spec), text, "Only the skeleton of this component was added."))
        self._finish(changed)
        return Amendment(changed, f"Skeleton for {', '.join(BY_ID[n].name for n in new)}", gaps=[text])

    def _finish(self, spec: Specification) -> None:
        spec.components = component_specs(self.manifest(spec))
        spec.languages = [p["language"] for p in spec.parameters["parts"]]

    def render(self, spec: Specification) -> dict[str, str]:
        files: dict[str, str] = {}
        for part in spec.parameters["parts"]:
            files.update(starter_files(part["language"], name=spec.slug, title=spec.title, path=part["path"]))
        rows = "\n".join(f"| [`{p['path']}/`]({p['path']}) | {BY_ID[p['language']].name} |" for p in spec.parameters["parts"])
        open_points = "\n".join(f"- {r.text}" for r in spec.requirements)
        files["README.md"] = f"# {spec.title}\n\n{spec.objective}\n\n**Status: skeleton.** Each part builds and has one test. None of the requirements below is implemented yet.\n\n{open_points}\n\n| Part | Language |\n|---|---|\n{rows}\n\nBuild and test commands are in `genii.json`.\n"
        files[".gitignore"] = "build/\ntarget/\ndist/\nnode_modules/\n.gradle/\n.kotlin/\n__pycache__/\n*.egg-info/\ntest-results.*\n.env\n.venv/\n"
        return files

    def manifest(self, spec: Specification) -> Manifest:
        parts = [BY_ID[p["language"]].component(p["path"], role=BY_ID[p["language"]].name) for p in spec.parameters["parts"]]
        return Manifest(name=spec.slug, title=spec.title, objective=spec.objective, components=parts, blueprint=self.describe())

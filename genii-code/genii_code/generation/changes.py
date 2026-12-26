"""Turns a changed specification into the smallest set of file changes, keeping edits made by hand."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from genii_code.core.models import ChangeSet, Conflict, FileChange, Manifest, Specification
from genii_code.generation.blueprints.base import Blueprint
from genii_code.project.project import Project
from genii_code.project.workspace import three_way_merge


@dataclass
class Regeneration:
    changes: ChangeSet
    conflicts: list[Conflict] = field(default_factory=list)
    #: The generator's complete output, to be kept as the base of later merges.
    generated: dict[str, str] = field(default_factory=dict)


def initial(blueprint: Blueprint, spec: Specification, manifest: Manifest) -> Regeneration:
    files = blueprint.render(spec)
    changes = [FileChange(path=p, action="create", content=text, agent=blueprint.owner(p, manifest), reason="new project") for p, text in sorted(files.items())]
    return Regeneration(ChangeSet(summary=spec.title, changes=changes), generated=files)


def regenerate(project: Project, blueprint: Blueprint, old: Specification, new: Specification, *, favour_update: bool = False) -> Regeneration:
    """Only files whose generated form differs between the two specifications are touched."""
    before, after = blueprint.render(old), blueprint.render(new)
    manifest = blueprint.manifest(new)
    workspace, result = project.workspace, Regeneration(ChangeSet(summary=new.title), generated=after)

    def change(path: str, action: str, content: str | None = None, merge: str = "clean") -> None:
        result.changes.changes.append(
            FileChange(path=path, action=action, content=content, base_sha=workspace.sha(path), agent=blueprint.owner(path, manifest), merge=merge)  # type: ignore[arg-type]
        )

    def conflict(path: str, reason: str) -> None:
        result.conflicts.append(Conflict(path=path, agent=blueprint.owner(path, manifest), reason=reason))

    for path in sorted(set(before) | set(after)):
        if before.get(path) == after.get(path):
            continue
        base = project.git.generated(path)
        base = base if base is not None else before.get(path, "")
        present = workspace.exists(path)
        current = workspace.read(path) if present else None
        if path not in after:
            if current is None:
                continue
            if current == base or favour_update:
                change(path, "delete")
            else:
                conflict(path, "The change removes this file, but it was edited.")
        elif path not in before:
            if current is None:
                change(path, "create", after[path])
            elif current != after[path]:
                if favour_update:
                    change(path, "modify", after[path])
                else:
                    conflict(path, "A different file with this name already exists.")
        elif current is None:
            if favour_update:
                change(path, "create", after[path])
            else:
                conflict(path, "The file was deleted after it was generated.")
        else:
            merged, clean = three_way_merge(base, current, after[path], favour_update=favour_update)
            if not clean:
                conflict(path, "The same lines were edited by hand.")
            elif merged != current:
                change(path, "modify", merged, "clean" if current == base else "merged")
    return result


def diff(project: Project | None, changes: ChangeSet) -> list[dict]:
    """Per file: a unified diff, counts, and the author, for review before anything is written."""
    rows = []
    for item in changes.changes:
        old = project.workspace.read(item.path) if project and project.workspace.exists(item.path) else ""
        lines = list(difflib.unified_diff(old.splitlines(), (item.content or "").splitlines(), f"a/{item.path}", f"b/{item.path}", lineterm=""))
        rows.append({
            "path": item.path, "action": item.action, "agent": item.agent, "merge": item.merge, "reason": item.reason,
            "added": sum(1 for x in lines if x.startswith("+") and not x.startswith("+++")), "removed": sum(1 for x in lines if x.startswith("-") and not x.startswith("---")),
            "diff": "\n".join(lines),
        })  # fmt: skip
    return rows

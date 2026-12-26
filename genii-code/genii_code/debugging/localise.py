"""Finds the change that broke a test, by experiment.

Between the last green checkpoint and now, some set of edits turned a passing test red. Delta debugging
(Zeller's ddmin) re-runs the failing component in a scratch copy with subsets of those edits until no
smaller subset still fails. The answer is therefore observed, not guessed.
"""

from __future__ import annotations

import difflib
import shutil
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from genii_code.core.models import ComponentManifest, Phase
from genii_code.execution.sandbox import Sandbox
from genii_code.execution.toolchains import BY_ID, missing_tools
from genii_code.project.project import Project
from genii_code.project.workspace import IGNORED_DIRS
from genii_code.testing.results import parse_results


@dataclass(frozen=True)
class Hunk:
    """One contiguous edit: lines [start, end) of the good version became `lines`. A whole file when `whole` is set."""

    path: str
    start: int
    end: int
    old: tuple[str, ...]
    new: tuple[str, ...]
    whole: str | None = None  # "added" | "deleted"

    def view(self) -> dict:
        return {"path": self.path, "line": self.start + 1, "removed": "".join(self.old), "added": "".join(self.new), "whole": self.whole}


@dataclass
class Culprit:
    hunks: list[Hunk]
    experiments: int
    candidates: int
    failing: list[str]


def hunks_between(good: dict[str, str | None], bad: dict[str, str | None]) -> list[Hunk]:
    found = []
    for path in sorted(set(good) | set(bad)):
        before, after = good.get(path), bad.get(path)
        if before == after:
            continue
        old, new = (before or "").splitlines(keepends=True), (after or "").splitlines(keepends=True)
        if before is None or after is None:
            found.append(Hunk(path, 0, len(old), tuple(old), tuple(new), "added" if before is None else "deleted"))
            continue
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if tag != "equal":
                found.append(Hunk(path, i1, i2, tuple(old[i1:i2]), tuple(new[j1:j2])))
    return found


def compose(good: dict[str, str | None], hunks: list[Hunk]) -> dict[str, str | None]:
    """The good version with a subset of the edits applied."""
    result = dict(good)
    by_path: dict[str, list[Hunk]] = {}
    for hunk in hunks:
        by_path.setdefault(hunk.path, []).append(hunk)
    for path, edits in by_path.items():
        if edits[0].whole:
            result[path] = None if edits[0].whole == "deleted" else "".join(edits[0].new)
            continue
        lines = (good[path] or "").splitlines(keepends=True)
        for hunk in sorted(edits, key=lambda h: -h.start):
            lines[hunk.start : hunk.end] = hunk.new
        result[path] = "".join(lines)
    return result


def ddmin(items: list, fails: Callable[[list], bool], budget: int) -> tuple[list, int]:
    """Smallest subset found that still fails. `fails(items)` must be true to begin with."""
    parts, used = 2, 0
    while len(items) >= 2 and used < budget:
        size = max(1, len(items) // parts)
        chunks = [items[i : i + size] for i in range(0, len(items), size)]
        reduced = False
        for subset in [*chunks, *([item for c in chunks if c is not chunk for item in c] for chunk in chunks if len(chunks) > 2)]:
            if used >= budget:
                break
            used += 1
            if fails(subset):
                items, parts, reduced = subset, max(2, parts - 1) if len(subset) > size else 2, True
                break
        if not reduced:
            if size == 1:
                break
            parts = min(len(items), parts * 2)
    return items, used


class Localiser:
    def __init__(self, project: Project, component: ComponentManifest, emit: Callable[..., None], cancelled: threading.Event | None = None, *, budget: int = 40) -> None:
        self.project, self.component, self.emit, self.cancelled = project, component, emit, cancelled
        self.budget = budget

    def run(self, checkpoint: str, failing: list[str]) -> Culprit | None:
        """The minimal edits since `checkpoint` that make the named tests, or the build, fail."""
        git, workspace = self.project.git, self.project.workspace
        changed = [p for p in git.run("diff", "--name-only", "--no-renames", "-z", checkpoint, git.snapshot()).split("\0") if p and not p.startswith(".genii/") and p != "genii.json"]
        good = {p: git.show(p, checkpoint) for p in changed}
        bad = {p: workspace.read(p) if workspace.exists(p) else None for p in changed}
        hunks = hunks_between(good, bad)
        if not hunks or missing_tools(self.component):
            return None
        with tempfile.TemporaryDirectory(prefix="genii-localise-") as tmp:
            copy = Path(tmp) / "repo"
            # Build output comes along, so experiments are incremental builds.
            skip = {".git", ".genii"} | (IGNORED_DIRS - {"target", "build", "dist", "node_modules", ".gradle"})
            shutil.copytree(self.project.repo, copy, ignore=lambda _d, names: [n for n in names if n in skip], symlinks=True)
            sandbox = Sandbox(copy, self.project.cache, self.project.settings)
            count = 0

            def fails(subset: list[Hunk]) -> bool:
                nonlocal count
                if self.cancelled is not None and self.cancelled.is_set():
                    return False
                count += 1
                for path, text in compose(good, subset).items():
                    target = copy / path
                    if text is None:
                        target.unlink(missing_ok=True)
                    elif not target.is_file() or target.read_text(encoding="utf-8", errors="replace") != text:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(text, encoding="utf-8")
                broken = self._broken(sandbox, copy, failing)
                self.emit("debug.experiment", number=count, edits=len(subset), of=len(hunks), fails=broken)
                return broken

            if fails([]) or not fails(hunks):
                return None  # not explained by the edits: the baseline fails too, or the failure does not repeat
            minimal, _ = ddmin(hunks, fails, self.budget)
        return Culprit(minimal, count, len(hunks), failing)

    def _broken(self, sandbox: Sandbox, copy: Path, failing: list[str]) -> bool:
        """True when the original failure shows. A different failure, such as a half-applied edit that does not compile, does not count."""
        toolchain = BY_ID[self.component.language]
        for phase in ("compile", "test"):
            for command in self.component.commands.get(phase, []):
                record = sandbox.run(command, phase=Phase(phase), network=False, component=self.component.name, cancelled=self.cancelled)
                if phase == "compile" and not record.ok:
                    return not failing
                if phase == "test":
                    if not failing:
                        return False
                    report = parse_results(self.component, record, copy)
                    now_failing = {f"{c.suite}::{c.name}" for c in report.cases if c.status in ("failed", "error")}
                    return bool(now_failing & set(failing)) or (toolchain.id != "python" and not report.executed and not failing)
        return False

"""The evidence ledger: what has actually been demonstrated about each component, and whether it still holds."""

from __future__ import annotations

import fnmatch

from genii_code.core.models import (
    ComponentManifest,
    Evidence,
    Level,
    Manifest,
    Requirement,
    RequirementStatus,
    TestReport,
)
from genii_code.core.text import count
from genii_code.execution.builder import BuildResult
from genii_code.project.project import Project
from genii_code.project.store import Store


class Ledger:
    def __init__(self, project: Project, store: Store) -> None:
        self.project, self.store = project, store

    def record(self, component: ComponentManifest, level: Level, ok: bool, *, execution_id: str | None = None, summary: str = "", data: dict | None = None) -> Evidence:
        item = Evidence(component=component.name, level=level, ok=ok, tree=self.project.fingerprint(component), execution_id=execution_id, summary=summary, data=data or {})
        self.store.add_record("evidence", self.project.slug, item)
        return item

    def record_build(self, result: BuildResult) -> None:
        by_name = {c.name: c for c in self.project.manifest.components}
        for name, outcome in result.components.items():
            component = by_name[name]
            compiled = [r for r in outcome.records if r.phase == "compile"]
            if compiled:
                self.record(component, Level.COMPILED, all(r.ok for r in compiled), execution_id=compiled[-1].id, summary=compiled[-1].command)
            report = outcome.report
            if report is None or outcome.status in ("missing", "blocked"):
                continue
            self.store.add_record("tests", self.project.slug, report)
            if report.executed:
                skipped = f", {report.skipped} skipped" if report.skipped else ""
                self.record(component, Level.TESTED, report.green, execution_id=report.execution_id, summary=f"{report.passed} passed, {report.failed} failed{skipped}",
                            data={"passed": report.passed, "failed": report.failed, "skipped": report.skipped})  # fmt: skip

    def status(self) -> list[dict]:
        """Per component and level: proven, failed, stale (sources changed since), none, or not_applicable."""
        manifest = self.project.manifest
        latest: dict[tuple[str, str], dict] = {}
        for item in self.store.records("evidence", self.project.slug, limit=2000):
            latest.setdefault((item["component"], item["level"]), item)
        verifiable = {name for c in manifest.components if c.commands.get("verify") for name in c.verifies}
        rows = []
        for component in manifest.components:
            tree = self.project.fingerprint(component, manifest)
            levels = {}
            for level in Level:
                item = latest.get((component.name, level.value))
                applicable = {
                    Level.GENERATED: True, Level.COMPILED: bool(component.commands.get("compile")), Level.TESTED: bool(component.commands.get("test")),
                    Level.BENCHMARKED: bool(component.commands.get("bench")), Level.VERIFIED: component.name in verifiable,
                }[level]  # fmt: skip
                if item is None:
                    levels[level.value] = {"state": "none" if applicable else "not_applicable"}
                    continue
                current = item["tree"] == tree or level is Level.GENERATED
                state = "stale" if not current else "proven" if item["ok"] else "failed"
                levels[level.value] = {"state": state, "summary": item["summary"], "at": item["at"], "execution_id": item["execution_id"], "data": item["data"]}
            rows.append({"component": component.name, "role": component.role, "language": component.language, "path": component.path, "levels": levels})
        return rows

    # ------------------------------------------------------------------ tests and requirements

    def reports(self) -> dict[str, TestReport]:
        """The latest test report of every component."""
        found: dict[str, TestReport] = {}
        for item in self.store.records("tests", self.project.slug, limit=500):
            found.setdefault(item["component"], TestReport.model_validate(item))
        return found


def as_of_now(requirements: list[Requirement], rows: list[dict]) -> list[Requirement]:
    """What the recorded results still say about the files as they are. `rows` comes from `Ledger.status`."""
    stale = {row["component"] for row in rows if row["levels"][Level.TESTED.value]["state"] == "stale"}
    shown = []
    for requirement in requirements:
        touched = sorted({t.split(":", 1)[0] for t in requirement.tests} & stale)
        if touched and requirement.status in (RequirementStatus.TESTED, RequirementStatus.FAILING):
            before = "passed" if requirement.status is RequirementStatus.TESTED else "failed"
            requirement = requirement.model_copy(update={"status": RequirementStatus.IMPLEMENTED, "note": f"Its tests {before} before {', '.join(touched)} changed. Run them again."})
        shown.append(requirement)
    return shown


def evaluate(requirements: list[Requirement], reports: dict[str, TestReport], manifest: Manifest) -> None:
    """Set each requirement's status from the tests that were really executed."""
    present = {c.name for c in manifest.components}
    for requirement in requirements:
        if requirement.status is RequirementStatus.NOT_IMPLEMENTED:
            continue
        if not requirement.tests:
            requirement.status, requirement.note = RequirementStatus.SPECIFIED, "No test is linked to this requirement, so nothing shows that it is met."
            continue
        relevant = [t for t in requirement.tests if t.split(":", 1)[0] in present]
        passed = failed = 0
        unproven = []
        for target in relevant:
            component, _, fragment = target.partition(":")
            report = reports.get(component)
            cases = [c for c in report.cases if fragment in f"{c.file or ''} {c.suite}::{c.name}" or fnmatch.fnmatch(c.name, fragment)] if report and report.executed else []
            ran = [c for c in cases if c.status != "skipped"]
            passed += sum(c.status == "passed" for c in ran)
            failed += sum(c.status in ("failed", "error") for c in ran)
            if not ran:
                unproven.append(target)
        if failed:
            requirement.status, requirement.note = RequirementStatus.FAILING, f"{failed} of {count(passed + failed, 'test')} {'fails' if failed == 1 else 'fail'}."
        elif passed and not unproven:
            requirement.status, requirement.note = RequirementStatus.TESTED, f"{count(passed, 'test')} passed."
        else:
            requirement.status = RequirementStatus.IMPLEMENTED
            requirement.note = f"{count(passed, 'test')} passed; not run: {', '.join(unproven)}." if passed else "No test of this requirement has run yet."

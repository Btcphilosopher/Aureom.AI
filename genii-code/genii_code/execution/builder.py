"""Builds and tests a project with its real toolchains, in the order its components depend on each other."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field

from genii_code.core.models import (
    ComponentManifest,
    Diagnostic,
    ExecutionRecord,
    Manifest,
    Phase,
    TestReport,
    sha256,
)
from genii_code.debugging.diagnostics import diagnose
from genii_code.execution.toolchains import BY_ID, ensure_python_env, missing_tools, run_with_retry
from genii_code.project.project import Project
from genii_code.testing.results import parse_results

#: Files that decide which packages a component needs. Dependencies are resolved again when one changes.
DEPENDENCY_FILES = {"pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Cargo.toml", "Cargo.lock", "build.gradle.kts", "settings.gradle.kts", "build.gradle",
                    "settings.gradle", "libs.versions.toml", "package.json", "package-lock.json", "go.mod", "go.sum", "DESCRIPTION"}  # fmt: skip
BUILD_PHASES = ("compile", "generate", "test")

Emit = Callable[..., None]


@dataclass
class ComponentResult:
    component: str
    #: passed | failed | blocked | missing | unchanged
    status: str = "passed"
    phase: str | None = None
    records: list[ExecutionRecord] = field(default_factory=list)
    report: TestReport | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    reason: str = ""

    def view(self) -> dict:
        return {
            "component": self.component, "status": self.status, "phase": self.phase, "reason": self.reason,
            "seconds": round(sum(r.seconds for r in self.records), 1), "executions": [r.id for r in self.records],
            "tests": None if self.report is None else {"executed": self.report.executed, "reason": self.report.reason, "passed": self.report.passed, "failed": self.report.failed, "skipped": self.report.skipped},
            "diagnostics": [d.model_dump(mode="json") for d in self.diagnostics[:20]],
        }  # fmt: skip


@dataclass
class BuildResult:
    components: dict[str, ComponentResult] = field(default_factory=dict)

    @property
    def green(self) -> bool:
        return bool(self.components) and all(r.status in ("passed", "unchanged") for r in self.components.values())

    @property
    def failures(self) -> list[ComponentResult]:
        return [r for r in self.components.values() if r.status == "failed"]

    @property
    def counts(self) -> dict[str, int]:
        reports = [r.report for r in self.components.values() if r.report]
        return {"passed": sum(r.passed for r in reports), "failed": sum(r.failed for r in reports), "skipped": sum(r.skipped for r in reports)}

    def view(self) -> dict:
        return {"green": self.green, "counts": self.counts, "components": [r.view() for r in self.components.values()]}


def order(manifest: Manifest) -> list[ComponentManifest]:
    """Components with their dependencies first. A cycle is an error in the manifest."""
    by_name = {c.name: c for c in manifest.components}
    done: list[ComponentManifest] = []
    visiting: set[str] = set()

    def visit(component: ComponentManifest) -> None:
        if component in done:
            return
        if component.name in visiting:
            raise ValueError(f"Components depend on each other in a circle at {component.name}.")
        visiting.add(component.name)
        for name in component.depends_on:
            if name not in by_name:
                raise ValueError(f"{component.name} depends on {name}, which does not exist.")
            visit(by_name[name])
        done.append(component)

    for component in manifest.components:
        visit(component)
    return done


def dependents(manifest: Manifest, names: set[str]) -> set[str]:
    """`names` and every component that builds on them."""
    affected = set(names)
    for component in order(manifest):
        if affected & set(component.depends_on):
            affected.add(component.name)
    return affected


class Builder:
    """Runs phases and reports each execution as it happens. It never edits a source file."""

    def __init__(self, project: Project, emit: Emit, cancelled: threading.Event | None = None, *, network: bool = True) -> None:
        self.project, self.emit, self.cancelled = project, emit, cancelled or threading.Event()
        self.network = network
        self._python_env = threading.Lock()

    def execute(self, component: ComponentManifest, phase: str, command: str) -> ExecutionRecord:
        toolchain = BY_ID.get(component.language)
        online = bool(self.network and toolchain and phase in toolchain.network)
        self.emit("exec.started", component=component.name, phase=phase, command=command)
        record = run_with_retry(
            self.project.sandbox, command, Phase(phase), network=online, component=component.name, cancelled=self.cancelled,
            on_output=lambda text: self.emit("exec.output", component=component.name, phase=phase, text=text, transient=True),
        )  # fmt: skip
        self.emit("exec.finished", component=component.name, phase=phase, record=record)
        return record

    # ------------------------------------------------------------------ dependencies

    def _dependency_hash(self, component: ComponentManifest) -> str:
        prefix = "" if component.path == "." else f"{component.path}/"
        files = [p for p in self.project.workspace.files(prefix) if p.rsplit("/", 1)[-1] in DEPENDENCY_FILES]
        return sha256("\0".join([*component.commands.get("resolve", []), *(f"{p}{self.project.workspace.sha(p)}" for p in files)]))

    def resolve(self, components: list[ComponentManifest]) -> dict[str, ComponentResult]:
        """Install dependencies where the files declaring them changed. This is the only phase with network access."""
        state_path = self.project.sandbox.state / "resolved.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        needed = [c for c in components if c.commands.get("resolve") and state.get(c.name) != self._dependency_hash(c)]
        results: dict[str, ComponentResult] = {}
        if any(c.language == "python" for c in components):
            with self._python_env:
                record = ensure_python_env(self.project.sandbox)
            if record is not None and not record.ok:
                return {c.name: self._failed(c, "resolve", [record]) for c in components if c.language == "python"}

        def one(component: ComponentManifest) -> ComponentResult:
            records = []
            for command in component.commands["resolve"]:
                records.append(self.execute(component, "resolve", command))
                if not records[-1].ok:
                    return self._failed(component, "resolve", records)
            return ComponentResult(component.name, records=records)

        with ThreadPoolExecutor(max_workers=3) as pool:
            for result in pool.map(one, needed):
                results[result.component] = result
        for component in needed:
            if results[component.name].status == "passed":
                state[component.name] = self._dependency_hash(component)  # lock files may have been written
        state_path.write_text(json.dumps(state))
        return results

    # ------------------------------------------------------------------ build and test

    def run(self, names: set[str] | None = None, phases: tuple[str, ...] = BUILD_PHASES) -> BuildResult:
        """Build the chosen components, each after the ones it depends on, independent ones side by side."""
        components = [c for c in order(self.project.manifest) if names is None or c.name in names]
        absent = {c.name: missing_tools(c) for c in components}
        ready = [c for c in components if not absent[c.name]]
        resolved = self.resolve(ready)
        results: dict[str, ComponentResult] = {}
        running: dict[Future[ComponentResult], str] = {}
        waiting = list(components)
        with ThreadPoolExecutor(max_workers=max(2, min(3, (os.cpu_count() or 2) - 1))) as pool:
            while waiting or running:
                for component in list(waiting):
                    pending = [d for d in component.depends_on if any(c.name == d for c in waiting) or d in running.values()]
                    if pending:
                        continue
                    waiting.remove(component)
                    broken = [d for d in component.depends_on if d in results and results[d].status in ("failed", "blocked", "missing") and results[d].phase != "test"]
                    earlier = resolved.get(component.name)
                    if absent[component.name]:
                        results[component.name] = self._skipped(component, "missing", f"Not installed on this machine: {', '.join(absent[component.name])}.")
                    elif broken:
                        results[component.name] = self._skipped(component, "blocked", f"{', '.join(broken)} did not build.")
                    elif self.cancelled.is_set():
                        results[component.name] = self._skipped(component, "blocked", "The job was cancelled.")
                    elif earlier and earlier.status == "failed":
                        results[component.name] = earlier
                    else:
                        running[pool.submit(self._build, component, phases, earlier)] = component.name
                if running:
                    done, _ = wait(running, return_when=FIRST_COMPLETED)
                    for future in done:
                        results[running.pop(future)] = future.result()
        return BuildResult({c.name: results[c.name] for c in components})

    def _build(self, component: ComponentManifest, phases: tuple[str, ...], resolved: ComponentResult | None) -> ComponentResult:
        result = ComponentResult(component.name, records=list(resolved.records) if resolved else [])
        for phase in phases:
            for command in component.commands.get(phase, []):
                record = self.execute(component, phase, command)
                result.records.append(record)
                if phase == "test":
                    result.report = parse_results(component, record, self.project.repo)
                    self.emit("tests.finished", component=component.name, report=result.report)
                    if not result.report.green:
                        failed = self._failed(component, "test", result.records, result.report)
                        failed.reason = result.report.reason or f"{result.report.failed} of {result.report.failed + result.report.passed} tests failed."
                        return failed
                elif not record.ok:
                    return self._failed(component, phase, result.records)
        return result

    def _failed(self, component: ComponentManifest, phase: str, records: list[ExecutionRecord], report: TestReport | None = None) -> ComponentResult:
        last = records[-1]
        reason = f"Stopped: {last.killed}." if last.killed else f"{phase} exited with {last.exit_code}."
        found = diagnose(last, component, self.project.sandbox, report)
        if phase != "test" and report is None and component.commands.get("test"):
            report = TestReport(component=component.name, executed=False, reason=f"Not run, because {phase} failed.")
        return ComponentResult(component.name, "failed", phase, records, report, found, reason)

    @staticmethod
    def _skipped(component: ComponentManifest, status: str, reason: str) -> ComponentResult:
        report = TestReport(component=component.name, executed=False, reason=reason)
        return ComponentResult(component.name, status, None, [], report, [], reason)

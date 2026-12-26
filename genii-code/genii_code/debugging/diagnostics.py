"""Reads the output of real compilers, sanitizers and test runners into one form.

A diagnostic always comes from text a tool printed. Locations are kept only when they point to a file of
the project, so an error deep inside a library is attributed to the project's own frame that led there.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator

from genii_code.core.models import ComponentManifest, Diagnostic, ExecutionRecord, TestReport
from genii_code.execution.sandbox import Sandbox

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

_GCC = re.compile(r"^(?P<path>[^\s:][^:\n]*):(?P<line>\d+):(?P<col>\d+): (?P<severity>fatal error|error|warning): (?P<message>.+?)(?: \[(?P<code>-W[\w=+-]+)\])?$", re.M)
_RUSTC = re.compile(r"^(?P<severity>error|warning)(?:\[(?P<code>E\d+)\])?: (?P<message>.+)\n\s*--> (?P<path>[^:\n]+):(?P<line>\d+):(?P<col>\d+)", re.M)
_KOTLIN = re.compile(r"^(?P<severity>[ew]): (?:file://)?(?P<path>[^:\n]+):(?P<line>\d+):(?P<col>\d+) (?P<message>.+)$", re.M)
_JAVAC = re.compile(r"^(?P<path>\S+\.java):(?P<line>\d+): (?P<severity>error|warning): (?P<message>.+)$", re.M)
_TSC = re.compile(r"^(?P<path>[^\s(][^(\n]*)\((?P<line>\d+),(?P<col>\d+)\): (?P<severity>error|warning) (?P<code>TS\d+): (?P<message>.+)$", re.M)
_GO = re.compile(r"^(?:vet: )?(?P<path>[\w./-]+\.go):(?P<line>\d+):(?P<col>\d+): (?P<message>.+)$", re.M)
_VERILOG = re.compile(r"^(?P<path>\S+\.s?vh?):(?P<line>\d+): (?:(?P<severity>error|warning): )?(?P<message>.+)$", re.M)
_PYTHON_SYNTAX = re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)\n(?:.*\n){0,3}?(?P<code>\w*(?:SyntaxError|IndentationError|TabError)): (?P<message>.+)')
_COMPILERS = {
    "c": ("gcc", _GCC), "cpp": ("g++", _GCC), "rust": ("rustc", _RUSTC), "kotlin": ("kotlinc", _KOTLIN), "java": ("javac", _JAVAC),
    "typescript": ("tsc", _TSC), "go": ("go", _GO), "systemverilog": ("iverilog", _VERILOG), "python": ("python", _PYTHON_SYNTAX),
}  # fmt: skip

_FRAMES = [
    re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<function>\S+))?'),  # Python
    re.compile(r"^(?P<path>[\w./-]+\.py):(?P<line>\d+): (?:in (?P<function>\S+)|\w)", re.M),  # pytest
    re.compile(r"#\d+ 0x[0-9a-f]+ in (?P<function>\S+) (?P<path>[^\s:]+):(?P<line>\d+)"),  # sanitizers
    re.compile(r"panicked at (?P<path>[^:\n]+):(?P<line>\d+):\d+"),  # Rust
    re.compile(r"at (?:(?P<function>[\w.$<>]+) )?\(?(?:file://)?(?P<path>/[^\s:()]+):(?P<line>\d+):\d+\)?"),  # Node
    re.compile(r"at (?P<function>[\w.$<> `-]+)\((?P<path>\w+\.(?:kt|java)):(?P<line>\d+)\)"),  # JVM
    re.compile(r"^\s*(?P<path>\w+_test\.go):(?P<line>\d+): ", re.M),  # Go
    re.compile(r"^(?P<path>[\w./-]+\.[ch](?:pp)?):(?P<line>\d+): failed", re.M),  # generated C tests
]
_RUNTIME = [
    ("address", re.compile(r"ERROR: (?P<tool>AddressSanitizer|LeakSanitizer|ThreadSanitizer|MemorySanitizer): (?P<message>[^\n]+)")),
    ("undefined", re.compile(r"^(?P<path>[^\s:]+):(?P<line>\d+):(?P<col>\d+): runtime error: (?P<message>.+)$", re.M)),
]
#: Problems that have the same meaning in every language.
_GENERAL: list[tuple[str, re.Pattern[str], str | None]] = [
    ("dependency", re.compile(r"ModuleNotFoundError: No module named '(?P<name>[\w.]+)'"), "Add {name} to the component's dependencies, or correct the import."),
    ("dependency", re.compile(r"Cannot find (?:module|package) '(?P<name>[^']+)'"), "Add {name} to the component's dependencies, or correct the import."),
    ("dependency", re.compile(r"ERROR: (?P<name>(?:Could not find a version|No matching distribution)[^\n]+)"), "Check the package name and the version range."),
    ("dependency", re.compile(r"error: no matching package named `(?P<name>[^`]+)` found"), "Check the crate name."),
    ("link", re.compile(r"undefined reference to [`'](?P<name>[^']+)'"), "Link the library or source file that defines {name}."),
    ("memory", re.compile(r"(?P<name>Segmentation fault|double free|stack smashing detected)"), "Build with sanitizers to find the first invalid access."),
    ("lock", re.compile(r"(?P<name>database is locked|deadlock detected)", re.I), None),
]  # fmt: skip


def diagnose(record: ExecutionRecord, component: ComponentManifest, sandbox: Sandbox, report: TestReport | None = None) -> list[Diagnostic]:
    """Diagnostics of one failed execution, most specific first."""
    output = _ANSI.sub("", record.output)
    found = list(_compiler(output, component, sandbox))
    if report is not None:
        found += _tests(report, component, sandbox)
    if not any(d.severity == "error" for d in found):
        found += _runtime(output, component, sandbox)
        found += _general(output, component)
    if not any(d.severity == "error" for d in found):
        text = _last_words(output)
        why = f"Stopped by GENII CODE: {record.killed} limit." if record.killed else f"{record.command.split()[0]} exited with {record.exit_code}."
        found.append(Diagnostic(tool=component.language, message=f"{why} {text}".strip(), kind=record.killed or "process"))
    return sorted(found, key=lambda d: {"error": 0, "warning": 1, "info": 2}[d.severity])


def locate(path: str, component: ComponentManifest, sandbox: Sandbox) -> str | None:
    """Project path for a location a tool printed. Tools print paths relative to several different directories."""
    if path.startswith("/") or path.startswith("file:"):
        relative = sandbox.relative(path)
        return relative if relative and (sandbox.repo / relative).is_file() else None
    bases = ("", component.path, f"{component.path}/build", f"{component.path}/dist")
    for base in bases:
        candidate = posixpath.normpath(posixpath.join(base, path))
        if not candidate.startswith("..") and (sandbox.repo / candidate).is_file():
            return candidate
    if "/" not in path:
        # The JVM prints only the file name.
        matches = [p for p in (sandbox.repo / component.path).rglob(path) if p.is_file() and "build" not in p.relative_to(sandbox.repo).parts]
        if len(matches) == 1:
            return matches[0].relative_to(sandbox.repo).as_posix()
    return None


def _compiler(output: str, component: ComponentManifest, sandbox: Sandbox) -> Iterator[Diagnostic]:
    if component.language not in _COMPILERS:
        return
    tool, pattern = _COMPILERS[component.language]
    seen = set()
    for m in pattern.finditer(output):
        groups = m.groupdict()
        path = locate(groups["path"], component, sandbox)
        key = (path, groups["line"], groups["message"])
        if key in seen or path is None:
            continue
        seen.add(key)
        severity = "warning" if (groups.get("severity") or "error").startswith("w") else "error"
        yield Diagnostic(tool=tool, severity=severity, message=groups["message"].strip(), code=groups.get("code"), path=path, line=int(groups["line"]), column=int(groups["col"]) if groups.get("col") else None)


def frames(text: str, component: ComponentManifest, sandbox: Sandbox) -> list[dict]:
    """Stack frames inside the project, in the order they were printed."""
    found = []
    for pattern in _FRAMES:
        for m in pattern.finditer(text):
            groups = m.groupdict()
            path = locate(groups["path"], component, sandbox)
            if path:
                found.append((m.start(), {"path": path, "line": int(groups["line"]), "function": groups.get("function")}))
    ordered = [frame for _, frame in sorted(found, key=lambda pair: pair[0])]
    return [f for i, f in enumerate(ordered) if i == 0 or (f["path"], f["line"]) != (ordered[i - 1]["path"], ordered[i - 1]["line"])]


def _tests(report: TestReport, component: ComponentManifest, sandbox: Sandbox) -> list[Diagnostic]:
    found = []
    for case in report.cases:
        if case.status not in ("failed", "error"):
            continue
        text = _ANSI.sub("", case.message)
        stack = frames(text, component, sandbox)
        # The innermost frame outside the tests is the best place to look; otherwise the test itself.
        inner = next((f for f in reversed(stack) if not re.search(r"(^|/)tests?(/|_)|Test\.", f["path"])), stack[-1] if stack else None)
        path = inner["path"] if inner else case.file if case.file and sandbox.repo.joinpath(case.file).is_file() else None
        found.append(Diagnostic(tool=f"{component.language} test", message=f"{case.name}: {_headline(text)}", path=path, line=inner["line"] if inner else None, kind="test", frames=stack[:20]))
    return found


def _headline(text: str) -> str:
    """The line of a failure message that says what went wrong."""
    errors = re.findall(r"^E\s+(\S.*)$", text, re.M)
    if errors:
        return errors[0][:300]
    panic = re.search(r"panicked at [^\n]+\n(?P<message>.+)", text)
    if panic:
        return panic["message"][:300]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return next((line for line in lines if re.search(r"error|expected|assert|fail", line, re.I)), lines[0] if lines else "failed without a message")[:300]


def _runtime(output: str, component: ComponentManifest, sandbox: Sandbox) -> Iterator[Diagnostic]:
    for kind, pattern in _RUNTIME:
        for m in pattern.finditer(output):
            groups = m.groupdict()
            stack = frames(output[m.start() : m.start() + 6000], component, sandbox)
            path = locate(groups["path"], component, sandbox) if groups.get("path") else stack[0]["path"] if stack else None
            line = int(groups["line"]) if groups.get("line") else stack[0]["line"] if stack else None
            yield Diagnostic(tool=groups.get("tool") or "UndefinedBehaviorSanitizer", message=groups["message"].strip(), path=path, line=line, kind=kind, frames=stack[:20])


def _general(output: str, component: ComponentManifest) -> Iterator[Diagnostic]:
    seen = set()
    for kind, pattern, advice in _GENERAL:
        for m in pattern.finditer(output):
            if m.group(0) in seen:
                continue
            seen.add(m.group(0))
            yield Diagnostic(tool=component.language, message=m.group(0), kind=kind, suggestion=advice.format(name=m["name"]) if advice else None)


def _last_words(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    telling = [line for line in lines if re.search(r"\berror\b|exception|failed|not found|denied", line, re.I)]
    return " | ".join((telling or lines)[-3:])[:600]

"""Registry of language toolchains, and the conformance probe that proves an integration works.

A language is reported as `verified` only after GENII CODE has, on this machine, built a small project
in it, seen its test pass, broken the project on purpose and seen the test fail. Anything less is
reported as exactly what it is: `installed`, `missing` or `editor-only`.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from genii_code.config import Settings
from genii_code.core.models import ComponentManifest, ExecutionRecord, Phase, ResultsSpec, now
from genii_code.execution.sandbox import Limits, Sandbox
from genii_code.generation.render import render_tree
from genii_code.testing.results import parse_results

STARTERS = Path(__file__).resolve().parent.parent / "generation" / "blueprints" / "starter" / "files"


@dataclass(frozen=True)
class Toolchain:
    id: str
    name: str
    agent: str
    extensions: tuple[str, ...]
    #: (binary, version command). All must be present for the toolchain to count as installed.
    binaries: tuple[tuple[str, str], ...] = ()
    #: Default commands by phase; `{path}` is the component directory.
    commands: dict[str, list[str]] = field(default_factory=dict)
    results: ResultsSpec | None = None
    #: Phases that need the network the first time.
    network: tuple[str, ...] = ()
    #: (file, original text, broken text): an edit that must turn the starter's test red.
    fault: tuple[str, str, str] | None = None

    @property
    def integrated(self) -> bool:
        return bool(self.commands)

    def component(self, path: str, name: str | None = None, role: str = "") -> ComponentManifest:
        def fill(text: str) -> str:
            return text.replace("{path}", path)

        results = self.results.model_copy(update={"path": fill(self.results.path)}) if self.results and self.results.path else self.results
        return ComponentManifest(
            name=name or path.replace("/", "-"), language=self.id, path=path, agent=self.agent, role=role,
            commands={phase: [fill(c) for c in commands] for phase, commands in self.commands.items()},
            results=results, requires=[b for b, _ in self.binaries],
        )  # fmt: skip


def _gradle(results_dir: str = "{path}/build/test-results/test") -> dict:
    return {
        "commands": {
            "resolve": ["gradle -p {path} --console=plain --no-daemon testClasses resolveDependencies"],
            "compile": ["gradle -p {path} --console=plain --no-daemon --offline testClasses"],
            "test": ["gradle -p {path} --console=plain --no-daemon --offline test --rerun"],
        },
        "results": ResultsSpec(format="junit", path=results_dir),
        "network": ("resolve",),
    }


def _cmake() -> dict:
    return {
        "commands": {
            "compile": ["cmake -S {path} -B {path}/build -G Ninja -DCMAKE_BUILD_TYPE=Release", "cmake --build {path}/build"],
            "test": ["ctest --test-dir {path}/build --output-on-failure --output-junit test-results.xml"],
        },
        "results": ResultsSpec(format="junit", path="{path}/build/test-results.xml"),
    }


TOOLCHAINS: tuple[Toolchain, ...] = (
    Toolchain(
        "python", "Python", "python", (".py", ".pyi"), (("python3", "python3 --version"),),
        {
            "resolve": ['pip install --quiet -e "{path}[dev]"'],
            "compile": ["python -m compileall -q {path}"],
            "test": ["python -m pytest {path} -q --junitxml={path}/test-results.xml -p no:cacheprovider"],
        },
        ResultsSpec(format="junit", path="{path}/test-results.xml"), ("resolve",),
        ("src/probe/__init__.py", 'return f"probe ', 'return f"broken '),
    ),
    Toolchain(
        "rust", "Rust", "rust", (".rs",), (("cargo", "cargo --version"), ("rustc", "rustc --version")),
        {
            "resolve": ["cargo fetch --manifest-path {path}/Cargo.toml"],
            "compile": ["cargo build --release --offline --manifest-path {path}/Cargo.toml"],
            "test": ["cargo test --offline --manifest-path {path}/Cargo.toml"],
        },
        ResultsSpec(format="cargo"), ("resolve",),
        ("src/lib.rs", 'format!("{} {}"', 'format!("{}-{}"'),
    ),
    Toolchain("c", "C", "cpp", (".c", ".h"), (("gcc", "gcc --version"), ("cmake", "cmake --version"), ("ninja", "ninja --version")),
              fault=("src/about.c", "probe", "broken"), **_cmake()),
    Toolchain("cpp", "C++", "cpp", (".cpp", ".cc", ".hpp", ".hh"), (("g++", "g++ --version"), ("cmake", "cmake --version"), ("ninja", "ninja --version")),
              fault=("src/about.cpp", "probe", "broken"), **_cmake()),
    Toolchain("kotlin", "Kotlin", "kotlin", (".kt", ".kts"), (("java", "java -version"), ("gradle", "gradle --version")),
              fault=("src/main/kotlin/About.kt", '"probe', '"broken'), **_gradle()),
    Toolchain("java", "Java", "kotlin", (".java",), (("java", "java -version"), ("javac", "javac -version"), ("gradle", "gradle --version")),
              fault=("src/main/java/probe/About.java", '"probe', '"broken'), **_gradle()),
    Toolchain(
        "javascript", "JavaScript", "javascript", (".js", ".mjs", ".cjs", ".jsx"), (("node", "node --version"),),
        {"test": ["node --test --test-reporter=spec --test-reporter-destination=stdout --test-reporter=junit "
                  "--test-reporter-destination={path}/test-results.xml {path}/test/*.test.js"]},
        ResultsSpec(format="junit", path="{path}/test-results.xml"), (),
        ("src/about.js", "probe", "broken"),
    ),
    Toolchain(
        "typescript", "TypeScript", "typescript", (".ts", ".tsx"), (("node", "node --version"), ("npm", "npm --version")),
        {
            "resolve": ["npm --prefix {path} install --no-audit --no-fund"],
            "compile": ["npm --prefix {path} run build"],
            "test": ["node --test --test-reporter=spec --test-reporter-destination=stdout --test-reporter=junit "
                     "--test-reporter-destination={path}/test-results.xml {path}/dist/test/*.test.js"],
        },
        ResultsSpec(format="junit", path="{path}/test-results.xml"), ("resolve",),
        ("src/about.ts", "probe", "broken"),
    ),
    Toolchain(
        "go", "Go", "systems", (".go",), (("go", "go version"),),
        {"compile": ["go -C {path} build ./..."], "test": ["go -C {path} test -count=1 -json ./..."]},
        ResultsSpec(format="gotest"), (), ("about.go", '"probe', '"broken'),
    ),
    Toolchain(
        "r", "R", "r", (".r", ".R"), (("Rscript", "Rscript --version"),),
        {"test": ["Rscript {path}/run_tests.R"]},
        ResultsSpec(format="testthat", path="{path}/test-results.json"), (), ("R/about.R", '"probe', '"broken'),
    ),
    Toolchain(
        "systemverilog", "SystemVerilog", "systems", (".sv", ".v", ".svh"), (("iverilog", "iverilog -V"),),
        {
            "compile": ["mkdir -p {path}/build && iverilog -g2012 -Wall -o {path}/build/sim.vvp {path}/rtl/*.sv {path}/tb/*.sv"],
            "test": ["vvp -N {path}/build/sim.vvp"],
        },
        ResultsSpec(format="tap"), (), ("rtl/counter.sv", "count + 1'b1", "count + 2'd2"),
    ),
    Toolchain(
        "sql", "SQL (SQLite)", "database", (".sql",), (("sqlite3", "sqlite3 --version"),),
        {"test": ["sqlite3 -batch :memory: < {path}/test.sql"]},
        ResultsSpec(format="tap"), (), ("schema.sql", "NOT NULL UNIQUE", "NOT NULL"),
    ),
    Toolchain("bash", "Bash", "systems", (".sh",), (("bash", "bash --version"),), {"test": ["bash {path}/test.sh"]},
              ResultsSpec(format="tap"), (), ("about.sh", '"probe', '"broken')),
    Toolchain("lua", "Lua", "systems", (".lua",), (("lua5.4", "lua5.4 -v"),), {"test": ["lua5.4 {path}/test.lua"]},
              ResultsSpec(format="tap"), (), ("about.lua", '"probe', '"broken')),
    Toolchain("ruby", "Ruby", "systems", (".rb",), (("ruby", "ruby --version"),), {"test": ["ruby {path}/test/test_about.rb"]},
              ResultsSpec(format="tap"), (), ("lib/about.rb", '"probe', '"broken')),
    Toolchain("php", "PHP", "javascript", (".php",), (("php", "php --version"),), {"test": ["php {path}/tests/about_test.php"]},
              ResultsSpec(format="tap"), (), ("src/about.php", '"probe', '"broken')),
    # Recognised by the editor and the NLP engine; no build integration exists yet, and none is claimed.
    Toolchain("csharp", "C#", "kotlin", (".cs",), (("dotnet", "dotnet --version"),)),
    Toolchain("julia", "Julia", "julia", (".jl",), (("julia", "julia --version"),)),
    Toolchain("swift", "Swift", "kotlin", (".swift",), (("swift", "swift --version"),)),
    Toolchain("dart", "Dart", "javascript", (".dart",), (("dart", "dart --version"),)),
    Toolchain("scala", "Scala", "kotlin", (".scala",), (("scala", "scala -version"),)),
    Toolchain("haskell", "Haskell", "systems", (".hs",), (("ghc", "ghc --version"),)),
    Toolchain("zig", "Zig", "systems", (".zig",), (("zig", "zig version"),)),
    Toolchain("vhdl", "VHDL", "systems", (".vhd", ".vhdl"), (("ghdl", "ghdl --version"),)),
    Toolchain("cuda", "CUDA", "performance", (".cu",), (("nvcc", "nvcc --version"),)),
)  # fmt: skip

BY_ID: dict[str, Toolchain] = {t.id: t for t in TOOLCHAINS}
#: Companion tools used by specific components or scanners, reported alongside the languages.
COMPANIONS = ("git", "verilator", "yosys", "psql", "docker", "ruff", "clangd", "rust-analyzer", "pyright-langserver",
              "typescript-language-server", "gopls", "bandit", "semgrep", "gitleaks", "trivy")  # fmt: skip


def for_path(path: str) -> Toolchain | None:
    suffix = Path(path).suffix
    return next((t for t in TOOLCHAINS if suffix and suffix in t.extensions), None)


def missing_tools(component: ComponentManifest) -> list[str]:
    toolchain = BY_ID.get(component.language)
    needed = [b for b, _ in toolchain.binaries] if toolchain else []
    return [tool for tool in dict.fromkeys([*needed, *component.requires]) if not shutil.which(tool)]


def ensure_python_env(sandbox: Sandbox) -> ExecutionRecord | None:
    """Create the project's virtual environment once. It lives in the cache, not in the repository."""
    if (sandbox.cache / "venv" / "bin" / "python").is_symlink() or (sandbox.cache / "venv" / "bin" / "python").exists():
        return None
    target = f"{sandbox.cache_root}/venv"
    command = f"uv venv --quiet --seed {target}" if shutil.which("uv") else f"python3 -m venv {target}"
    return sandbox.run(command, phase=Phase.RESOLVE, network=True, component="python-environment")


def versions(sandbox: Sandbox, languages: Iterable[str]) -> dict[str, str]:
    """Version strings reported by the tools themselves, as run inside the sandbox."""
    found: dict[str, str] = {}
    for language in dict.fromkeys(languages):
        toolchain = BY_ID.get(language)
        for binary, command in toolchain.binaries if toolchain else ():
            if binary in found or not shutil.which(binary):
                continue
            record = sandbox.run(command, phase=Phase.PROBE, limits=Limits(wall_seconds=60))
            lines = [line.strip() for line in record.output.splitlines() if line.strip() and not line.startswith(("Picked up", "---"))]
            if lines:
                found[binary] = lines[0].removeprefix("Welcome to ").rstrip("!")
    return found


# --------------------------------------------------------------------------- conformance


@dataclass
class Conformance:
    id: str
    name: str
    status: str  # verified | failed | installed | missing | editor-only
    detail: str = ""
    versions: dict[str, str] = field(default_factory=dict)
    checked_at: str | None = None
    seconds: float = 0.0


def verify(toolchain: Toolchain, settings: Settings) -> Conformance:
    """Build and test the starter project, then prove that a real defect is detected."""
    absent = [b for b, _ in toolchain.binaries if not shutil.which(b)]
    if not toolchain.integrated:
        found = "" if absent else " The compiler is installed, but GENII CODE has no build integration for it."
        return Conformance(toolchain.id, toolchain.name, "editor-only", "Syntax highlighting only." + found)
    if absent:
        return Conformance(toolchain.id, toolchain.name, "missing", f"Not installed: {', '.join(absent)}.")
    with tempfile.TemporaryDirectory(prefix="genii-probe-") as tmp:
        repo, cache = Path(tmp) / "repo", Path(tmp) / "cache"
        repo.mkdir()
        cache.mkdir()
        for path, content in starter_files(toolchain.id, name="probe", title="Conformance probe").items():
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        sandbox = Sandbox(repo, cache, settings)
        component = toolchain.component(toolchain.id)
        result = Conformance(toolchain.id, toolchain.name, "failed", checked_at=now())
        result.versions = versions(sandbox, [toolchain.id])
        if toolchain.id == "python":
            ensure_python_env(sandbox)

        def execute(phases: tuple[str, ...]) -> tuple[ExecutionRecord | None, object | None]:
            for phase in phases:
                for command in component.commands.get(phase, []):
                    record = run_with_retry(sandbox, command, Phase(phase), network=phase in toolchain.network)
                    result.seconds += record.seconds
                    if phase == "test":
                        return record, parse_results(component, record, repo)
                    if not record.ok:
                        return record, None
            return None, None

        record, report = execute(("resolve", "compile", "test"))
        if report is None or not report.green:
            result.detail = f"The starter project did not pass.\n{record.output[-1500:] if record else ''}"
            return result
        good = report.passed
        if toolchain.fault:
            file, old, new = toolchain.fault
            target = repo / toolchain.id / file
            text = target.read_text()
            if old not in text:
                result.detail = f"Probe is out of date: fault text not found in {file}."
                return result
            target.write_text(text.replace(old, new, 1))
            _, report = execute(("compile", "test"))
            if report is None or report.failed == 0:
                result.detail = "A deliberately broken project was not reported as failing."
                return result
        result.status = "verified"
        result.detail = f"Built and passed {good} test(s); a deliberate defect was detected."
        result.seconds = round(result.seconds, 1)
        return result


def verify_all(settings: Settings, ids: Iterable[str] | None = None, on_result: Callable[[Conformance], None] | None = None) -> list[Conformance]:
    chosen = [BY_ID[i] for i in ids] if ids else list(TOOLCHAINS)
    results: list[Conformance] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(lambda t: verify(t, settings), chosen):
            results.append(result)
            if on_result:
                on_result(result)
    path = settings.home / "toolchains.json"
    known = {c["id"]: c for c in json.loads(path.read_text())} if path.exists() else {}
    known.update({r.id: r.__dict__ for r in results})
    path.write_text(json.dumps(list(known.values()), indent=2))
    return results


def status(settings: Settings) -> list[Conformance]:
    """Last known conformance of every language, without running anything."""
    path = settings.home / "toolchains.json"
    known = {c["id"]: Conformance(**c) for c in json.loads(path.read_text())} if path.exists() else {}
    rows = []
    for toolchain in TOOLCHAINS:
        absent = [b for b, _ in toolchain.binaries if not shutil.which(b)]
        if toolchain.id in known and not (absent and known[toolchain.id].status == "verified"):
            rows.append(known[toolchain.id])
        elif not toolchain.integrated:
            rows.append(Conformance(toolchain.id, toolchain.name, "editor-only", "Syntax highlighting only."))
        elif absent:
            rows.append(Conformance(toolchain.id, toolchain.name, "missing", f"Not installed: {', '.join(absent)}."))
        else:
            rows.append(Conformance(toolchain.id, toolchain.name, "installed", "Found, not yet verified on this machine."))
    return rows


#: Signs of a transient registry problem, worth retrying with backoff rather than reporting as a build failure.
_TRANSIENT = ("429", "Too Many Requests", "502 Bad Gateway", "503 Service", "Connection reset", "Read timed out",
              "timed out", "ECONNRESET", "ETIMEDOUT", "Temporary failure in name resolution", "Could not GET")  # fmt: skip


def run_with_retry(sandbox: Sandbox, command: str, phase: Phase, *, network: bool, attempts: int = 4, **kwargs) -> ExecutionRecord:
    """Run a command; when it needed the network and failed for a transient reason, back off and retry."""
    for attempt in range(attempts if network else 1):
        record = sandbox.run(command, phase=phase, network=network, **kwargs)
        if record.ok or not network or not any(sign in record.output for sign in _TRANSIENT):
            break
        if attempt < attempts - 1:
            time.sleep(2 * 3**attempt)
    return record


def starter_files(language: str, *, name: str, title: str, path: str | None = None) -> dict[str, str]:
    """Smallest complete project in a language: one function, one test, a real build."""
    pkg = "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_") or "app"
    if pkg[0].isdigit():
        pkg = f"app_{pkg}"
    params = {"pkg": pkg, "dist": pkg.replace("_", "-"), "rpkg": pkg.replace("_", "."), "title": title}
    tree = render_tree(STARTERS / language, params)
    return {f"{path or language}/{file}": content for file, content in tree.items()}

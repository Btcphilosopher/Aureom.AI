"""Shared data model.

Every agent, tool and API endpoint exchanges these types. Nothing here performs I/O.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def sha256(content: str | bytes) -> str:
    data = content.encode() if isinstance(content, str) else content
    return hashlib.sha256(data).hexdigest()


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- specification


class Intent(StrEnum):
    CREATE_PROJECT = "create_project"
    ADD_FEATURE = "add_feature"
    OPTIMISE = "optimise"
    REFACTOR = "refactor"
    DEBUG = "debug"
    RUN_TESTS = "run_tests"
    BUILD = "build"
    EXPLAIN = "explain"
    REVIEW = "review"
    SECURITY_REVIEW = "security_review"
    DIAGRAM = "diagram"
    EXPORT = "export"
    GIT = "git"
    STATUS = "status"
    UNKNOWN = "unknown"


class Mode(StrEnum):
    PLAN = "plan"
    REVIEW = "review"
    ASSISTED = "assisted"
    AUTONOMOUS = "autonomous"
    TEST = "test"
    DEBUG = "debug"
    REFACTOR = "refactor"
    SECURITY = "security"


class RequirementStatus(StrEnum):
    SPECIFIED = "specified"
    NOT_IMPLEMENTED = "not_implemented"
    IMPLEMENTED = "implemented"
    TESTED = "tested"
    FAILING = "failing"


class Requirement(Model):
    id: str
    text: str
    kind: Literal["functional", "constraint", "quality"] = "functional"
    feature: str | None = None
    status: RequirementStatus = RequirementStatus.SPECIFIED
    #: Tests whose results decide the status, as path globs or test-name fragments.
    tests: list[str] = Field(default_factory=list)
    note: str | None = None


class ComponentSpec(Model):
    name: str
    role: str
    language: str
    path: str
    agent: str
    description: str = ""


class Specification(Model):
    title: str
    slug: str
    objective: str
    application_type: str
    languages: list[str] = Field(default_factory=list)
    components: list[ComponentSpec] = Field(default_factory=list)
    requirements: list[Requirement] = Field(default_factory=list)
    locales: list[str] = Field(default_factory=list)
    databases: list[str] = Field(default_factory=list)
    blueprint: str | None = None
    features: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    #: Which engine produced the specification: "rules" or the model identifier.
    analysed_by: str = "rules"
    version: int = 1


class PlanStep(Model):
    id: str
    title: str
    agent: str
    phase: str
    depends_on: list[str] = Field(default_factory=list)
    detail: str = ""


class Plan(Model):
    steps: list[PlanStep]
    #: True when the available engines can implement everything that was asked.
    complete: bool = True
    gaps: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- changes


class FileChange(Model):
    path: str
    action: Literal["create", "modify", "delete"]
    content: str | None = None
    #: Hash of the content the author based this change on. None means "must not exist yet".
    base_sha: str | None = None
    agent: str
    reason: str = ""
    executable: bool = False
    #: How the change met the current file: "clean", or "merged" with edits made since generation.
    merge: Literal["clean", "merged"] = "clean"


class ChangeSet(Model):
    id: str = Field(default_factory=lambda: new_id("chg"))
    summary: str
    changes: list[FileChange] = Field(default_factory=list)

    @property
    def paths(self) -> list[str]:
        return [c.path for c in self.changes]


class Conflict(Model):
    path: str
    agent: str
    reason: str


# --------------------------------------------------------------------------- execution


class Phase(StrEnum):
    RESOLVE = "resolve"
    COMPILE = "compile"
    GENERATE = "generate"
    TEST = "test"
    LINT = "lint"
    BENCH = "bench"
    VERIFY = "verify"
    PREVIEW = "preview"
    RUN = "run"
    TERMINAL = "terminal"
    PROBE = "probe"


class ExecutionRecord(Model):
    id: str = Field(default_factory=lambda: new_id("exe"))
    component: str | None = None
    phase: Phase
    command: str
    cwd: str = "."
    started_at: str = Field(default_factory=now)
    seconds: float = 0.0
    exit_code: int | None = None
    #: Set when GENII stopped the process: "timeout", "memory", "processes", "cancelled".
    killed: str | None = None
    network: bool = False
    #: "bubblewrap" (namespaces, read-only system) or "process" (rlimits and clean environment only).
    isolation: str = "none"
    peak_memory_mb: float = 0.0
    output: str = ""
    truncated: bool = False
    log_path: str | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and self.killed is None


class TestCase(Model):
    __test__ = False
    name: str
    suite: str = ""
    file: str | None = None
    status: Literal["passed", "failed", "error", "skipped"]
    seconds: float = 0.0
    message: str = ""


class TestReport(Model):
    __test__ = False
    component: str
    execution_id: str | None = None
    executed: bool = True
    #: Why nothing was executed (missing toolchain, failed build...).
    reason: str | None = None
    cases: list[TestCase] = Field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for c in self.cases if c.status == status)

    @property
    def passed(self) -> int:
        return self.count("passed")

    @property
    def failed(self) -> int:
        return self.count("failed") + self.count("error")

    @property
    def skipped(self) -> int:
        return self.count("skipped")

    @property
    def green(self) -> bool:
        return self.executed and self.failed == 0 and self.passed > 0


class Diagnostic(Model):
    """A problem reported by a real tool, in one normal form for every language."""

    tool: str
    severity: Literal["error", "warning", "info"] = "error"
    message: str
    code: str | None = None
    path: str | None = None
    line: int | None = None
    column: int | None = None
    kind: str = "compile"
    frames: list[dict[str, Any]] = Field(default_factory=list)
    suggestion: str | None = None


# --------------------------------------------------------------------------- evidence


class Level(StrEnum):
    """What has actually been demonstrated about a component. Each level needs its own proof."""

    GENERATED = "generated"
    COMPILED = "compiled"
    TESTED = "tested"
    BENCHMARKED = "benchmarked"
    VERIFIED = "verified"


class Evidence(Model):
    component: str
    level: Level
    ok: bool
    #: Hash of the component's files when the proof was produced. A different hash now means "stale".
    tree: str
    execution_id: str | None = None
    at: str = Field(default_factory=now)
    summary: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- manifest


class ResultsSpec(Model):
    format: Literal["junit", "cargo", "gotest", "tap", "testthat"]
    path: str | None = None


class ComponentManifest(Model):
    name: str
    language: str
    path: str
    agent: str
    role: str = ""
    commands: dict[str, list[str]] = Field(default_factory=dict)
    results: ResultsSpec | None = None
    #: Components whose build output this one needs.
    depends_on: list[str] = Field(default_factory=list)
    #: How it talks to them, by component name. Shown in diagrams.
    interface: dict[str, str] = Field(default_factory=dict)
    #: Components whose results the `verify` command checks independently.
    verifies: list[str] = Field(default_factory=list)
    #: Tools that must be installed.
    requires: list[str] = Field(default_factory=list)


class Manifest(Model):
    """`genii.json` at the root of every project: how to build, test and reproduce it anywhere."""

    schema_version: int = 1
    name: str
    title: str
    objective: str = ""
    components: list[ComponentManifest] = Field(default_factory=list)
    blueprint: dict[str, Any] | None = None
    #: Tool versions observed on the machine that last built the project.
    toolchains: dict[str, str] = Field(default_factory=dict)
    #: Exact dependency versions observed after resolution, per component.
    dependencies: dict[str, list[str]] = Field(default_factory=dict)


# --------------------------------------------------------------------------- agents


class AgentMessage(Model):
    """Structured message on the agent bus. Ownership disputes and hand-offs are recorded here."""

    id: str = Field(default_factory=lambda: new_id("msg"))
    at: str = Field(default_factory=now)
    sender: str
    recipient: str
    kind: Literal["assignment", "handoff", "change_request", "grant", "refusal", "finding", "report"]
    subject: str
    body: str = ""
    paths: list[str] = Field(default_factory=list)
    reply_to: str | None = None


class Job(Model):
    id: str = Field(default_factory=lambda: new_id("job"))
    project: str | None = None
    instruction: str
    mode: Mode = Mode.ASSISTED
    intent: Intent | None = None
    #: queued | running | waiting (for an approval) | completed | failed | cancelled | needs_input | interrupted
    status: str = "queued"
    created_at: str = Field(default_factory=now)
    started_at: str | None = None
    finished_at: str | None = None
    #: The process running it, so that another one can tell whether it is still alive.
    worker: str | None = None
    #: One or two sentences on the outcome.
    summary: str = ""
    error: str | None = None
    #: Everything the user interface shows for this job: analysis, plan, changes, build, tests.
    result: dict[str, Any] = Field(default_factory=dict)


class Approval(Model):
    id: str = Field(default_factory=lambda: new_id("apr"))
    job_id: str
    action: str
    title: str
    detail: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending", "approved", "rejected", "expired"] = "pending"
    created_at: str = Field(default_factory=now)
    decided_at: str | None = None


class Event(Model):
    seq: int = 0
    job_id: str | None = None
    project: str | None = None
    at: str = Field(default_factory=now)
    type: str
    agent: str | None = None
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)

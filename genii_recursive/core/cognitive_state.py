"""The state of a run: what the layers pass to each other, and what is kept of every iteration."""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from collections import Counter
from enum import StrEnum
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field

from ..infrastructure.events import EventLog
from ..infrastructure.generation_cache import GenerationCache
from ..infrastructure.model_adapter import (
    GenerationRequest,
    GenerationResult,
    ModelRegistry,
    Role,
    parse_reply,
    reply_schema,
)
from ..infrastructure.sandbox import CallReport, SandboxResult
from ..infrastructure.task_scheduler import TaskScheduler
from ..verification.formal import FormalModel, FormalResult
from .config import BudgetSettings

Reply = TypeVar("Reply", bound=BaseModel)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# Layer 3: hypotheses and candidates


class Hypothesis(BaseModel):
    """A way to approach the problem, stated before it is carried out."""

    id: str = Field(default_factory=lambda: new_id("hyp"))
    strategy: str
    proposed_solution: str = ""
    assumptions: list[str] = Field(default_factory=list)
    required_evidence: list[str] = Field(default_factory=list)
    expected_outcome: str = ""
    weaknesses: list[str] = Field(default_factory=list)
    verification_procedure: str = ""


class Candidate(BaseModel):
    """One version of a solution, S(t). Versions are added and never changed or removed."""

    id: str = Field(default_factory=lambda: new_id("cand"))
    node_id: str
    branch_id: str
    iteration: int
    parent_id: str | None = None
    strategy: str
    # How the answer came about: the model's own words, a program in the sandbox, or the solver.
    method: Literal["model", "sandbox", "solver"] = "model"
    model: str = ""
    reasoning: str = ""
    answer: str | None = None
    # Answers with the same key say the same thing. For code, the key is how it behaves.
    answer_key: str | None = None
    code: str | None = None
    formal: FormalModel | None = None
    assumptions: list[str] = Field(default_factory=list)
    problem: str | None = None


# Layer 4: criticism


class IssueKind(StrEnum):
    CONTRADICTION = "contradiction"
    INCORRECT_ASSUMPTION = "incorrect_assumption"
    MATHEMATICAL_ERROR = "mathematical_error"
    MISSING_VARIABLE = "missing_variable"
    UNSUPPORTED_CONCLUSION = "unsupported_conclusion"
    DATA_INCONSISTENCY = "data_inconsistency"
    ALTERNATIVE_EXPLANATION = "alternative_explanation"
    UNCERTAINTY = "uncertainty"
    FAILED_CHECK = "failed_check"
    NO_ANSWER = "no_answer"


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"


SEVERITY_WEIGHT = {Severity.CRITICAL: 1.0, Severity.MAJOR: 0.5, Severity.MINOR: 0.15}


class Issue(BaseModel):
    """A specific fault: what is wrong, how bad it is, what shows it, and what would put it right."""

    kind: IssueKind
    severity: Severity
    statement: str
    evidence: str
    correction: str = ""
    # Who found it. Only a finding that a calculation, a test or the problem text confirms is `grounded`.
    source: str
    grounded: bool = False
    status: Literal["open", "resolved", "dismissed"] = "open"

    @property
    def fingerprint(self) -> str:
        """The same for the same mistake made twice."""
        words = " ".join(sorted(set(self.evidence.lower().split())))
        return hashlib.sha256(f"{self.kind}|{words}".encode()).hexdigest()[:16]


class Critique(BaseModel):
    candidate_id: str
    issues: list[Issue] = Field(default_factory=list)
    critics: list[str] = Field(default_factory=list)

    @property
    def open_issues(self) -> list[Issue]:
        return [i for i in self.issues if i.status == "open"]

    @property
    def grounded_issues(self) -> list[Issue]:
        return [i for i in self.open_issues if i.grounded]


# Layer 6: verification


class Outcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    INCONCLUSIVE = "inconclusive"


class Check(BaseModel):
    """One independent test of a candidate."""

    name: str
    outcome: Outcome
    detail: str = ""
    # Whether a failure proves the candidate wrong and a pass is strong evidence that it is right.
    conclusive: bool = False
    # What the check relies on: the problem as given, a calculation, or another reading by a model.
    basis: Literal["problem", "calculation", "model"] = "calculation"
    # A correct value the check worked out on the way, if there is one.
    expected: str | None = None
    passed: int = 0
    total: int = 0


class Verdict(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


class VerificationReport(BaseModel):
    candidate_id: str
    verdict: Verdict = Verdict.INCONCLUSIVE
    checks: list[Check] = Field(default_factory=list)
    reason: str = ""

    def of(self, name: str) -> Check | None:
        return next((c for c in self.checks if c.name == name), None)


# Quality and iterations


class Quality(BaseModel):
    """Q(S) = w1 A + w2 C + w3 V + w4 R + w5 K.

    A is an estimate from evidence, since the true answer is not known while a problem is being solved.
    """

    accuracy: float
    consistency: float
    verification: float
    completeness: float
    knowledge: float
    total: float
    # What `accuracy` was estimated from: the outcomes of the checks and the agreement of other candidates.
    evidence: dict[str, float] = Field(default_factory=dict)


class Iteration(BaseModel):
    """One pass of a branch through the cycle, S(t) to S(t+1). Kept whether or not the result was accepted."""

    index: int
    node_id: str
    branch_id: str
    # S(t), and the S(t+1) proposed in its place.
    base_id: str | None
    candidate_id: str
    critique: Critique | None = None
    report: VerificationReport
    quality: Quality
    delta: float | None = None
    accepted: bool
    reason: str
    tokens: int = 0
    seconds: float = 0
    at: float = Field(default_factory=time.time)


class BranchState(StrEnum):
    REASONING = "reasoning"
    CRITICISING = "criticising"
    IMPROVING = "improving"
    VERIFYING = "verifying"
    WAITING = "waiting"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    PRUNED = "pruned"
    STOPPED = "stopped"
    FAILED = "failed"


class Branch(BaseModel):
    """One line of reasoning about one problem node."""

    id: str = Field(default_factory=lambda: new_id("br"))
    node_id: str
    strategy: str
    hypothesis: Hypothesis
    state: BranchState = BranchState.REASONING
    # The version the branch stands by now.
    current_id: str | None = None
    note: str = ""

    @property
    def active(self) -> bool:
        return self.state not in (BranchState.PRUNED, BranchState.STOPPED, BranchState.FAILED)


class Cycle(BaseModel):
    """The state of a node after a cycle over all its branches."""

    index: int
    best_id: str | None
    answer: str | None
    answer_key: str | None = None
    quality: float
    delta: float | None
    # A disagreement between branches that evidence has not settled yet.
    conflicts: list[str] = Field(default_factory=list)
    tokens: int = 0
    seconds: float = 0


class Stop(StrEnum):
    QUALITY_REACHED = "quality_reached"
    MAX_ITERATIONS = "max_iterations"
    DIMINISHING_RETURNS = "diminishing_returns"
    REPEATED_ERROR = "repeated_error"
    NOT_WORTH_IT = "expected_gain_too_small"
    NOTHING_TO_IMPROVE = "nothing_to_improve"
    BUDGET = "budget_exhausted"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    FAILED = "failed"


# Compute


class Usage(BaseModel):
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tool_runs: int = 0
    # Time spent in the model, added up over calls that ran side by side.
    model_seconds: float = 0
    by_purpose: Counter[str] = Field(default_factory=Counter)
    by_node: Counter[str] = Field(default_factory=Counter)

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class RunStopped(Exception):
    """A limit was reached. The best result so far is still used."""

    def __init__(self, stop: Stop, detail: str) -> None:
        super().__init__(detail)
        self.stop = stop
        self.detail = detail


class RunContext:
    """Everything a layer may use during a run. All model calls and tool runs are paid for here."""

    def __init__(
        self,
        scheduler: TaskScheduler,
        models: ModelRegistry,
        budget: BudgetSettings,
        log: EventLog | None = None,
        cache: GenerationCache | None = None,
        seed: int = 0,
    ) -> None:
        self.scheduler = scheduler
        self.models = models
        self.budget = budget
        self.log = log or EventLog()
        self.cache = cache
        self.seed = seed
        self.usage = Usage()
        self.started = time.monotonic()
        self._reserved = 0
        self._cancelled = asyncio.Event()

    @property
    def seconds(self) -> float:
        return time.monotonic() - self.started

    @property
    def tokens_left(self) -> int:
        return max(0, self.budget.max_tokens - self.usage.tokens - self._reserved)

    @property
    def share_used(self) -> float:
        """How much of the tightest limit is spent, from 0 to 1."""
        b = self.budget
        return max(self.usage.tokens / b.max_tokens, self.usage.model_calls / b.max_model_calls, self.seconds / b.max_seconds)

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def check(self) -> None:
        """Raise RunStopped when the run must not start anything new."""
        if self.cancelled:
            raise RunStopped(Stop.CANCELLED, "The run was cancelled")
        if self.seconds >= self.budget.max_seconds:
            raise RunStopped(Stop.TIMEOUT, f"The time limit of {self.budget.max_seconds:g} s was reached")

    async def _limited(self, work: Any) -> Any:
        """Await `work`, but not beyond a cancellation or the time limit."""
        task = asyncio.ensure_future(work)
        cancelled = asyncio.ensure_future(self._cancelled.wait())
        try:
            left = max(0.0, self.budget.max_seconds - self.seconds)
            await asyncio.wait({task, cancelled}, timeout=left, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return task.result()
            self.check()
            raise RunStopped(Stop.TIMEOUT, f"The time limit of {self.budget.max_seconds:g} s was reached")
        finally:
            cancelled.cancel()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def generate(
        self, role: Role, purpose: str, request: GenerationRequest, node_id: str | None = None,
        branch_id: str | None = None, priority: int = 0,
    ) -> GenerationResult:  # fmt: skip
        self.check()
        request = request.model_copy(update={"seed": request.seed + self.seed})
        # Reserved before the call, so that branches running side by side cannot overspend together.
        expected = sum(len(m.content) for m in request.messages) // 3 + request.max_tokens
        if self.usage.model_calls + 1 > self.budget.max_model_calls:
            raise RunStopped(Stop.BUDGET, f"The limit of {self.budget.max_model_calls} model calls was reached")
        if expected > self.tokens_left:
            raise RunStopped(Stop.BUDGET, f"The limit of {self.budget.max_tokens} tokens was reached")
        self._reserved += expected
        self.usage.model_calls += 1
        self.log.add("model_call_started", node_id, branch_id, role=role, purpose=purpose)
        try:

            async def call() -> dict[str, Any]:
                return await self.scheduler.submit("generate", {"role": role, "request": request.model_dump()}, priority)

            identity = self.models.get(role).identity
            work = self.cache.fetch(identity, request, call) if self.cache else call()
            result = GenerationResult.model_validate(await self._limited(work))
        finally:
            self._reserved -= expected
        self.usage.prompt_tokens += result.prompt_tokens
        self.usage.completion_tokens += result.completion_tokens
        self.usage.model_seconds += result.seconds
        self.usage.by_purpose[purpose] += result.tokens
        if node_id:
            self.usage.by_node[node_id] += result.tokens
        self.log.add(
            "model_call_finished", node_id, branch_id, role=role, purpose=purpose, model=result.model,
            tokens=result.tokens, seconds=round(result.seconds, 3), total_tokens=self.usage.tokens,
        )  # fmt: skip
        return result

    async def ask(
        self, role: Role, purpose: str, schema: type[Reply], system: str, user: str, *, max_tokens: int = 400,
        node_id: str | None = None, branch_id: str | None = None, temperature: float = 0.0,
    ) -> Reply | None:  # fmt: skip
        """A structured reply, or None when the model gave nothing that fits."""
        request = GenerationRequest.ask(system, user, max_tokens=max_tokens, temperature=temperature, json_schema=reply_schema(schema))
        return parse_reply((await self.generate(role, purpose, request, node_id, branch_id)).text, schema)

    async def _tool(self, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.check()
        if self.usage.tool_runs + 1 > self.budget.max_tool_runs:
            raise RunStopped(Stop.BUDGET, f"The limit of {self.budget.max_tool_runs} tool runs was reached")
        self.usage.tool_runs += 1
        return await self._limited(self.scheduler.submit(kind, payload))

    async def run_code(self, code: str, files: dict[str, str] | None = None) -> SandboxResult:
        return SandboxResult.model_validate(await self._tool("run_code", {"code": code, "files": files}))

    async def call_code(self, code: str, calls: list[str], shared: bool = False) -> CallReport:
        payload = {"code": code, "calls": calls, "shared": shared}
        return CallReport.model_validate(await self._tool("call_code", payload))

    async def solve(self, model: FormalModel) -> FormalResult:
        return FormalResult.model_validate(await self._tool("solve", {"model": model.model_dump()}))

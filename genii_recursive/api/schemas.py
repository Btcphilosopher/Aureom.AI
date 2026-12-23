"""What the API takes and gives. A run itself is sent as the engine's own `RunRecord`."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.answers import AnswerKind
from ..core.cognitive_state import Candidate, Critique, Quality, VerificationReport
from ..core.problem_representation import Dataset, Domain, Problem

ProfileName = Literal["single", "recursive", "parallel", "full"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunRequest(Strict):
    text: str = Field(min_length=3, max_length=20_000)
    domain: Domain | None = None
    answer_kind: AnswerKind | None = None
    choices: list[str] = Field(default_factory=list, max_length=50)
    unit: str | None = Field(None, max_length=40)
    # Columns of equal length, as in {"dose": [1, 2], "yield": [3.5, 4.1]}.
    dataset: dict[str, list[float | str | None]] | None = None
    profile: ProfileName = "full"
    max_iterations: int | None = Field(None, ge=0, le=20)
    max_branches: int | None = Field(None, ge=1, le=10)
    # Lower limits than the configured ones for this run. They cannot be raised from here.
    max_tokens: int | None = Field(None, ge=1)
    max_seconds: float | None = Field(None, gt=0)

    def problem(self) -> Problem:
        return Problem(
            text=self.text, domain=self.domain, answer_kind=self.answer_kind, choices=self.choices, unit=self.unit,
            dataset=Dataset(columns=self.dataset) if self.dataset else None,
        )  # fmt: skip


class RunSummary(BaseModel):
    id: str
    # `queued`: it waits for a free place. The others are the states of the run itself.
    status: Literal["queued", "running", "finished", "cancelled", "failed"]
    problem: str
    profile: str
    answer: str | None = None
    verdict: str | None = None
    confidence: float | None = None
    cycles: int = 0
    tokens: int = 0
    seconds: float = 0
    started_at: float = 0
    stop: str | None = None
    # Still in this process, so its events can be followed.
    live: bool = False


class GraphNode(BaseModel):
    id: str
    kind: Literal["problem", "memory", "branch", "candidate", "critique", "synthesis"]
    label: str
    state: str
    # Position in time: cycle number for candidates and critiques.
    cycle: int | None = None
    problem_id: str | None = None
    branch_id: str | None = None
    quality: float | None = None
    accuracy: float | None = None
    detail: str = ""
    # What a model is doing for this node at this moment, such as "critic: criticism". Empty when nothing runs.
    activity: list[str] = Field(default_factory=list)


class GraphEdge(BaseModel):
    source: str
    target: str
    kind: Literal["part", "needs", "recalled", "explores", "produces", "criticised", "revised", "refused", "chosen", "disagrees"]


class Graph(BaseModel):
    """The state of a run as a graph. Every node stands for something that exists in the run's record."""

    run_id: str
    status: str
    # Number of the last event this graph includes.
    sequence: int = 0
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class CandidateView(BaseModel):
    candidate: Candidate
    report: VerificationReport
    quality: Quality
    critique: Critique | None = None
    accepted: bool
    reason: str
    is_best: bool


class Comparison(BaseModel):
    a: CandidateView
    b: CandidateView
    same_answer: bool
    # Lines of the reasoning or program, as in a unified diff.
    difference: list[str]
    # Checks with another outcome: name, outcome in a, outcome in b.
    checks: list[tuple[str, str, str]]


class Status(BaseModel):
    version: str
    models: dict[str, str]
    # For every model None, or what is wrong with it.
    model_problems: dict[str, str | None]
    separate_verifier: bool
    sandbox: str
    sandbox_problem: str | None
    scheduler: str
    memory: str | None
    calibrated: bool
    calibration: str
    policy_active: bool
    observations: int
    running: int
    queued: int
    limits: dict[str, Any]


class ErrorReply(BaseModel):
    detail: str

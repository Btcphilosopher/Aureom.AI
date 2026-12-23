"""Keeps every version of every solution, with where it came from and what became of it. Nothing is ever dropped."""

from __future__ import annotations

from ..core.cognitive_state import (
    Branch,
    Candidate,
    Critique,
    Hypothesis,
    Iteration,
    Quality,
    VerificationReport,
)


class CandidateManager:
    def __init__(self, node_id: str) -> None:
        self.node_id = node_id
        self.branches: dict[str, Branch] = {}
        self.candidates: dict[str, Candidate] = {}
        self.reports: dict[str, VerificationReport] = {}
        self.critiques: dict[str, Critique] = {}
        self.quality: dict[str, Quality] = {}
        self.iterations: list[Iteration] = []

    def open_branch(self, hypothesis: Hypothesis) -> Branch:
        branch = Branch(node_id=self.node_id, strategy=hypothesis.strategy, hypothesis=hypothesis)
        self.branches[branch.id] = branch
        return branch

    def add(self, candidate: Candidate, report: VerificationReport, quality: Quality) -> None:
        if candidate.id in self.candidates:
            raise ValueError(f"{candidate.id} is already recorded; a new version needs a new candidate")
        self.candidates[candidate.id] = candidate
        self.reports[candidate.id] = report
        self.quality[candidate.id] = quality

    def current(self) -> list[Candidate]:
        """The version each branch stands by, pruned branches included: their evidence still counts."""
        return [self.candidates[b.current_id] for b in self.branches.values() if b.current_id]

    def active(self) -> list[Branch]:
        return [b for b in self.branches.values() if b.active and b.current_id]

    def lineage(self, candidate_id: str) -> list[Candidate]:
        """A version and all versions it was made from, oldest first."""
        chain = []
        current: str | None = candidate_id
        while current:
            candidate = self.candidates[current]
            chain.append(candidate)
            current = candidate.parent_id
        return chain[::-1]

    def tried_keys(self, branch_id: str) -> set[str]:
        return {c.answer_key for c in self.candidates.values() if c.branch_id == branch_id and c.answer_key}

"""Compares candidates. Agreement counts, but only as far as the candidates could have failed separately."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from ..core.answers import AnswerKind, same_answer
from ..core.cognitive_state import Branch, BranchState, Candidate, Quality, Verdict, VerificationReport
from ..core.problem_representation import ProblemState

# How strongly two wrong candidates tend to be wrong together. The benchmark measures this for a given model.
SAME_MODEL_SAME_METHOD = 0.8
SAME_MODEL_OTHER_METHOD = 0.4
OTHER_MODEL = 0.2

_VERDICT_ORDER = {Verdict.ACCEPTED: 2, Verdict.INCONCLUSIVE: 1, Verdict.REJECTED: 0}


@dataclass(frozen=True)
class Support:
    """How many independent candidates the agreeing and the disagreeing ones amount to."""

    agreeing: float
    disagreeing: float


def _words(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z_]{3,}|\d+(?:\.\d+)?", text.lower()))


def agree(a: Candidate, b: Candidate, state: ProblemState) -> bool:
    """Whether two candidates give the same answer. Programs do when they behave the same."""
    if a.answer_key is None or b.answer_key is None:
        return False
    if state.answer_kind is AnswerKind.CODE:
        return a.answer_key == b.answer_key
    return same_answer(a.answer, b.answer, state.answer_kind, max(state.tolerance, 1e-3), state.choices)


def by_answer(candidates: list[Candidate], state: ProblemState) -> list[list[Candidate]]:
    """Candidates grouped by what they answer. Those without an answer are left out."""
    groups: list[list[Candidate]] = []
    for candidate in candidates:
        if candidate.answer_key is None:
            continue
        group = next((g for g in groups if agree(g[0], candidate, state)), None)
        if group is None:
            groups.append([candidate])
        else:
            group.append(candidate)
    return groups


def dependence(a: Candidate, b: Candidate) -> float:
    """Between 0, wholly separate, and 1, the same thing twice."""
    same_model = SAME_MODEL_SAME_METHOD if a.method == b.method else SAME_MODEL_OTHER_METHOD
    base = same_model if a.model == b.model else OTHER_MODEL
    x, y = _words(a.reasoning), _words(b.reasoning)
    overlap = len(x & y) / len(x | y) if x and y else 0.0
    return max(base, overlap)


def effective_count(candidates: list[Candidate]) -> float:
    """n**2 / sum(R) for the matrix R of pairwise dependence: n if all are separate, 1 if all are copies."""
    n = len(candidates)
    if n <= 1:
        return float(n)
    matrix = np.eye(n)
    for i in range(n):
        for j in range(i):
            matrix[i, j] = matrix[j, i] = dependence(candidates[i], candidates[j])
    return float(n * n / matrix.sum())


class HypothesisRanker:
    def __init__(self, prune_margin: float) -> None:
        self.prune_margin = prune_margin

    @staticmethod
    def support(candidate: Candidate, others: list[Candidate], state: ProblemState) -> Support:
        """The backing of a candidate among the versions the other branches stand by."""
        groups = by_answer([c for c in others if c.branch_id != candidate.branch_id], state)
        agreeing = next((g for g in groups if agree(g[0], candidate, state)), [])
        against = [effective_count(g) for g in groups if g is not agreeing]
        return Support(agreeing=effective_count([candidate, *agreeing]) - 1, disagreeing=max(against, default=0.0))

    @staticmethod
    def order(candidates: list[Candidate], quality: dict[str, Quality], reports: dict[str, VerificationReport]) -> list[Candidate]:
        """Best first: what verification says, then quality, then the earlier version."""
        return sorted(
            candidates,
            key=lambda c: (-_VERDICT_ORDER[reports[c.id].verdict], -quality[c.id].total, c.iteration, c.id),
        )

    @staticmethod
    def conflicts(candidates: list[Candidate], reports: dict[str, VerificationReport], state: ProblemState) -> list[str]:
        """Answers that contradict each other and have not been rejected."""
        groups = by_answer([c for c in candidates if reports[c.id].verdict is not Verdict.REJECTED], state)
        if len(groups) < 2:
            return []
        code = state.answer_kind is AnswerKind.CODE
        return [
            f"{', '.join(c.strategy for c in g)}: {f'behaviour {k + 1}' if code else (g[0].answer or '')[:60]}"
            for k, g in enumerate(groups)
        ]

    def prune(
        self, branches: list[Branch], best: Candidate, quality: dict[str, Quality],
        reports: dict[str, VerificationReport], candidates: dict[str, Candidate], state: ProblemState,
    ) -> list[Branch]:  # fmt: skip
        """Give up branches that fall far behind the best, or repeat it. Their results are kept."""
        pruned = []
        for branch in branches:
            if not branch.current_id or branch.current_id == best.id:
                continue
            current = candidates[branch.current_id]
            behind = quality[best.id].total - quality[current.id].total
            if behind > self.prune_margin:
                branch.note = f"quality {quality[current.id].total:.2f} is {behind:.2f} below the best branch"
            elif agree(current, best, state):
                if reports[best.id].verdict is Verdict.INCONCLUSIVE:
                    # Both would be criticised for the same answer. One of them is enough.
                    branch.note = "it reached the same answer as the best branch"
                else:
                    continue
            else:
                continue
            branch.state = BranchState.PRUNED
            pruned.append(branch)
        return pruned

"""Compares what a solution takes for granted with what the problem says."""

from __future__ import annotations

from ..core.answers import AnswerKind
from ..core.cognitive_state import Candidate, Issue, IssueKind, Severity
from ..core.problem_representation import ProblemState, numbers_grounded, quantities_in


def solution_text(candidate: Candidate) -> str:
    """Everything a solution states: its reasoning, its program or its formal model."""
    formal = "\n".join(candidate.formal.statements) if candidate.formal else ""
    return "\n".join(filter(None, [candidate.reasoning, candidate.code, formal]))


def unused_quantities(candidate: Candidate, state: ProblemState) -> list[str]:
    """Numbers given as digits in the problem that the solution never mentions."""
    used = [q.value for q in quantities_in(solution_text(candidate))]
    given = [q for q in state.quantities if q.text[:1].isdigit()]
    return [
        q.text for q in given
        if not any(abs(q.value - u) <= 1e-9 or abs(q.value / 100 - u) <= 1e-9 for u in used)
    ]  # fmt: skip


class AssumptionAnalyser:
    def issues(self, candidate: Candidate, state: ProblemState) -> list[Issue]:
        if state.answer_kind is AnswerKind.CODE:
            return []
        found = []
        for assumption in candidate.assumptions:
            if not numbers_grounded(assumption, state.definition):
                found.append(
                    Issue(kind=IssueKind.INCORRECT_ASSUMPTION, severity=Severity.MAJOR, source="problem text",
                          statement=f"It assumes something the problem does not state: {assumption}",
                          evidence="The number in it is not in the problem.", grounded=True,
                          correction="Use only what the problem states, or say why the value must hold.")
                )  # fmt: skip
        if state.dataset is None and (unused := unused_quantities(candidate, state)):
            found.append(
                Issue(kind=IssueKind.MISSING_VARIABLE, severity=Severity.MINOR, source="problem text", grounded=True,
                      statement=f"It never uses {', '.join(unused[:4])}.",
                      evidence="The problem gives this and the solution does not mention it.",
                      correction="Include it, or say why it does not matter.")
            )  # fmt: skip
        return found

"""Q(S) = w1 A + w2 C + w3 V + w4 R + w5 K.

A, accuracy: the probability of being right, from the evidence (evaluation/calibration.py). It is an estimate. The true
   answer is unknown while a problem is being solved, and nothing here has access to it.
C, consistency: falls with every open fault that shows a contradiction.
V, verification: how strong the tests are that the solution passed. Zero for a rejected solution.
R, completeness: whether everything asked for is there.
K, knowledge: how much of what the problem states the solution takes into account.
"""

from __future__ import annotations

import re

from ..core.answers import answer_key
from ..core.cognitive_state import (
    SEVERITY_WEIGHT,
    Candidate,
    Critique,
    IssueKind,
    Outcome,
    Quality,
    Verdict,
    VerificationReport,
)
from ..core.config import QualityWeights
from ..core.problem_representation import ProblemState, quantities_in
from ..critic.assumption_analyser import solution_text, unused_quantities
from ..evaluation.calibration import CorrectnessModel, evidence_features
from ..hypotheses.hypothesis_ranker import Support

# How far passing a check goes towards a full verification.
STRENGTH = {
    "examples": 0.9, "equations": 0.98, "statistic": 0.95, "formal_model": 0.6, "second_solution": 0.5,
    "arithmetic": 0.15, "probing": 0.15, "integration": 0.1, "types": 0.1, "static_analysis": 0.05,
    "dimensions": 0.1, "constants": 0.1, "reproduction": 0.05,
}  # fmt: skip
_CONTRADICTIONS = {
    IssueKind.CONTRADICTION, IssueKind.MATHEMATICAL_ERROR, IssueKind.DATA_INCONSISTENCY,
    IssueKind.UNSUPPORTED_CONCLUSION, IssueKind.INCORRECT_ASSUMPTION,
}  # fmt: skip


class QualityEvaluator:
    def __init__(self, correctness: CorrectnessModel) -> None:
        self.correctness = correctness

    def evaluate(
        self, candidate: Candidate, state: ProblemState, report: VerificationReport, critique: Critique | None,
        support: Support, weights: QualityWeights, separate_verifier: bool, solved_children: float = 1.0,
    ) -> Quality:  # fmt: skip
        accuracy, evidence = 0.0, {}
        if candidate.answer_key is not None and candidate.problem is None:
            features = evidence_features(candidate, report, support.agreeing, support.disagreeing, separate_verifier)
            accuracy = self.correctness.probability(features)
            evidence = {name: value for name, value in features.items() if value}
        parts = {
            "accuracy": accuracy,
            "consistency": self._consistency(critique, report),
            "verification": self._verification(report, separate_verifier),
            "completeness": self._completeness(candidate, state, solved_children),
            "knowledge": self._knowledge(candidate, state),
        }
        return Quality(**parts, total=sum(getattr(weights, name) * value for name, value in parts.items()), evidence=evidence)

    @staticmethod
    def _consistency(critique: Critique | None, report: VerificationReport) -> float:
        score = 1.0
        if (arithmetic := report.of("arithmetic")) and arithmetic.total:
            score *= arithmetic.passed / arithmetic.total
        for issue in critique.open_issues if critique else []:
            if issue.kind in _CONTRADICTIONS and issue.kind is not IssueKind.MATHEMATICAL_ERROR:
                # An opinion that nothing confirms counts for little.
                score *= 1 - SEVERITY_WEIGHT[issue.severity] * (0.6 if issue.grounded else 0.15)
        return score

    @staticmethod
    def _verification(report: VerificationReport, separate_verifier: bool) -> float:
        if report.verdict is Verdict.REJECTED:
            return 0.0
        open_part, doubt = 1.0, 1.0
        for check in report.checks:
            strength = STRENGTH.get(check.name, 0.0)
            if check.basis == "model" and not separate_verifier:
                strength *= 0.5
            if check.outcome is Outcome.PASS:
                open_part *= 1 - strength
            elif check.outcome is Outcome.FAIL:
                doubt *= 1 - strength
        return (1 - open_part) * doubt

    @staticmethod
    def _completeness(candidate: Candidate, state: ProblemState, solved_children: float) -> float:
        if candidate.answer is None:
            return 0.0
        readable = answer_key(candidate.answer, state.answer_kind, state.choices) is not None
        if state.entry_point:
            readable = f"def {state.entry_point}(" in candidate.answer
        given = [q for q in state.quantities if q.text[:1].isdigit()] if not state.entry_point else []
        used = 1 - len(unused_quantities(candidate, state)) / len(given) if given and not state.dataset else 1.0
        return (float(readable) + used + solved_children) / 3

    @staticmethod
    def _knowledge(candidate: Candidate, state: ProblemState) -> float:
        """The share of the stated facts and conditions that the solution mentions, by number or by wording."""
        statements = [*state.known, *state.constraints]
        if not statements:
            return 1.0 if candidate.answer is not None else 0.0
        text = solution_text(candidate).lower()
        values = [q.value for q in quantities_in(text)]

        def covered(statement: str) -> bool:
            numbers = [q.value for q in quantities_in(statement)]
            if numbers:
                return all(any(abs(n - v) <= 1e-9 for v in values) for n in numbers)
            words = set(re.findall(r"[a-z]{4,}", statement.lower()))
            return not words or sum(w[:5] in text for w in words) >= len(words) / 2

        return sum(map(covered, statements)) / len(statements)

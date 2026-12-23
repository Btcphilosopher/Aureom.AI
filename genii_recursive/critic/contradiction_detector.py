"""Finds where a solution contradicts itself, by calculation and by comparing what it says with what it concludes."""

from __future__ import annotations

import re

from ..core.answers import AnswerKind, close, parse_number
from ..core.cognitive_state import Candidate, Issue, IssueKind, Severity
from ..core.problem_representation import ProblemState
from ..verification.mathematical_verifier import arithmetic_claims


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in re.findall(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?", text) if n.strip(",-")]


class ContradictionDetector:
    def issues(self, candidate: Candidate, state: ProblemState) -> list[Issue]:
        if candidate.method != "model" or state.answer_kind is AnswerKind.CODE:
            return []
        return [*self._calculations(candidate), *self._conclusion(candidate, state)]

    def _calculations(self, candidate: Candidate) -> list[Issue]:
        found = []
        for claim, value, _, holds in arithmetic_claims(candidate.reasoning):
            if not holds:
                left = re.split(r"[=≈]", claim)[0].strip()
                found.append(
                    Issue(kind=IssueKind.MATHEMATICAL_ERROR, severity=Severity.CRITICAL, source="calculation",
                          statement=f"The calculation {claim} is wrong.", evidence=f"{left} is {value:.6g}",
                          correction=f"Use {left} = {value:.6g} and redo what depends on it.", grounded=True)
                )  # fmt: skip
        return found[:4]

    def _conclusion(self, candidate: Candidate, state: ProblemState) -> list[Issue]:
        """An answer that appears nowhere in the reasoning does not follow from it."""
        if state.answer_kind is not AnswerKind.NUMBER or candidate.answer is None:
            return []
        value = parse_number(candidate.answer)
        body = re.sub(r"(?im)^.*\banswer\b\W*[:=].*$", "", candidate.reasoning)
        stated = _numbers(body)
        if value is None or len(stated) < 3 or any(close(value, abs(n), 5e-3) or close(value, n, 5e-3) for n in stated):
            return []
        # The reasoning may write the value as a fraction or a calculation that was never finished.
        if any(close(value, side, 5e-3) for _, a, b, _ in arithmetic_claims(body) for side in (a, b)):
            return []
        return [
            Issue(kind=IssueKind.UNSUPPORTED_CONCLUSION, severity=Severity.MAJOR, source="calculation", grounded=True,
                  statement=f"The answer {candidate.answer} does not appear in the reasoning.",
                  evidence=f"The reasoning ends with {stated[-1]:g}.",
                  correction="State the answer that the reasoning leads to, or show how it was reached.")
        ]  # fmt: skip

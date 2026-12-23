"""Layer 7, GENII-SYNTHESIS. Puts the final answer together, with what is verified, what is not and what was assumed.

The answer is the one that was verified, word for word. No model rewrites it, since that could introduce a new mistake.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..hypotheses.candidate_manager import CandidateManager
from ..verification.mathematical_verifier import arithmetic_claims
from .answers import AnswerKind
from .cognitive_state import Candidate, Outcome, Verdict
from .problem_representation import ProblemState


class Claim(BaseModel):
    statement: str
    status: Literal["verified", "uncertain", "refuted", "assumed"]
    evidence: str


class Synthesis(BaseModel):
    answer: str | None = None
    explanation: str = ""
    verdict: Verdict = Verdict.INCONCLUSIVE
    confidence: float = 0.0
    # False until the correctness model has been fitted to labelled results: the number is then only an ordering.
    calibrated: bool = False
    claims: list[Claim] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)


class GeniiSynthesis:
    def combine(
        self, state: ProblemState, manager: CandidateManager, best: Candidate | None, calibrated: bool,
        conflicts: list[str], parts: list[tuple[str, str | None, bool]],
    ) -> Synthesis:  # fmt: skip
        """`parts` are the subproblems as (title, answer, verified)."""
        if best is None or best.answer is None:
            return Synthesis(uncertainties=["No approach produced an answer."])
        report, quality = manager.reports[best.id], manager.quality[best.id]
        result = Synthesis(
            answer=best.answer,
            explanation=self._explain(best, state),
            verdict=report.verdict,
            confidence=round(quality.accuracy, 4),
            calibrated=calibrated,
        )
        for check in report.checks:
            status: Literal["verified", "uncertain", "refuted"] = "uncertain"
            if check.outcome is Outcome.PASS:
                status = "verified"
            elif check.outcome is Outcome.FAIL:
                status = "refuted" if check.conclusive else "uncertain"
            result.claims.append(Claim(statement=f"Check of {check.name.replace('_', ' ')}", status=status, evidence=check.detail))
        if best.method == "model" and state.answer_kind is not AnswerKind.CODE:
            for claim, value, _, holds in arithmetic_claims(best.reasoning):
                evidence = "recalculated" if holds else f"the left side is {value:.6g}"
                result.claims.append(Claim(statement=claim, status="verified" if holds else "refuted", evidence=evidence))
        for title, answer, verified in parts:
            result.claims.append(
                Claim(statement=f"{title}: {answer or 'not solved'}", status="verified" if verified else "uncertain",
                      evidence="result of a subproblem")
            )  # fmt: skip
        result.claims += [Claim(statement=a, status="assumed", evidence="stated by the approach") for a in best.assumptions]
        result.uncertainties = self._uncertainties(state, manager, best, calibrated, conflicts)
        return result

    @staticmethod
    def _explain(best: Candidate, state: ProblemState) -> str:
        if best.method == "solver" and best.formal:
            return "The solver derived this from:\n" + "\n".join(best.formal.statements)
        if best.method == "sandbox" and best.code:
            return f"This program computed it:\n{best.code}"
        return best.reasoning if state.answer_kind is not AnswerKind.CODE else "The function meets the examples as listed."

    @staticmethod
    def _uncertainties(
        state: ProblemState, manager: CandidateManager, best: Candidate, calibrated: bool, conflicts: list[str]
    ) -> list[str]:
        report = manager.reports[best.id]
        found = []
        if report.verdict is not Verdict.ACCEPTED:
            found.append(f"The answer is {'rejected' if report.verdict is Verdict.REJECTED else 'not confirmed'}: {report.reason}")
        elif not any(c.conclusive and c.outcome is Outcome.PASS for c in report.checks):
            found.append("It rests on independent readings by a model, not on a decisive check.")
        if conflicts:
            found.append("Approaches disagree: " + "; ".join(conflicts))
        critique = manager.critiques.get(best.id)
        for issue in critique.open_issues if critique else []:
            found.append(f"Open criticism ({issue.source}): {issue.statement}")
        found += [f"The problem does not say: {m}" for m in state.missing]
        if not calibrated:
            found.append("The confidence has not been calibrated against measured results.")
        return found

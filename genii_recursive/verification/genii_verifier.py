"""Layer 6, GENII-VERIFIER. Tests a candidate by whatever its domain allows, and may reject it.

Verdicts come from checks, never from the candidate's own confidence. A failed check that decides the matter rejects.
Readings by a model do not decide alone: they reject only when two of them agree with each other against the candidate.
"""

from __future__ import annotations

from ..core.answers import answer_key, same_answer
from ..core.cognitive_state import Candidate, Check, Outcome, RunContext, Verdict, VerificationReport
from ..core.problem_representation import ProblemState
from .code_verifier import CodeVerifier
from .evidence_verifier import EvidenceVerifier
from .logical_verifier import IndependentReadings, LogicalVerifier
from .mathematical_verifier import MathematicalVerifier


class GeniiVerifier:
    def __init__(self) -> None:
        self.mathematical = MathematicalVerifier()
        self.code = CodeVerifier()
        self.evidence = EvidenceVerifier()
        self.logical = LogicalVerifier()

    async def verify(
        self, candidate: Candidate, state: ProblemState, context: RunContext, readings: IndependentReadings
    ) -> VerificationReport:
        report = VerificationReport(candidate_id=candidate.id)
        if candidate.problem or candidate.answer is None:
            report.verdict = Verdict.REJECTED
            report.reason = candidate.problem or "there is no answer"
            return report
        if state.entry_point:
            report.checks = await self.code.checks(candidate, state, context)
        else:
            if answer_key(candidate.answer, state.answer_kind, state.choices) is None:
                report.verdict = Verdict.REJECTED
                report.reason = f"the answer {candidate.answer[:80]!r} is not a {state.answer_kind.value}"
                return report
            report.checks = [
                *await self.mathematical.checks(candidate, state),
                *await self.evidence.checks(candidate, state, context),
            ]
            # What the question itself settles needs no second opinion.
            if not any(c.conclusive for c in report.checks):
                report.checks += await self.logical.checks(candidate, state, context, readings)
        report.verdict, report.reason = self._judge(report.checks, state, context)
        return report

    @staticmethod
    def _judge(checks: list[Check], state: ProblemState, context: RunContext) -> tuple[Verdict, str]:
        failed = [c for c in checks if c.outcome is Outcome.FAIL]
        passed = [c for c in checks if c.outcome is Outcome.PASS]
        for check in failed:
            # A function whose result depends on earlier calls gives the examples' results only once.
            if check.conclusive or check.name in ("bounds", "integration"):
                return Verdict.REJECTED, check.detail
        for check in passed:
            if check.conclusive and check.basis == "problem":
                return Verdict.ACCEPTED, check.detail
        against = [c.expected for c in failed if c.basis == "model" and c.expected]
        if len(against) >= 2 and same_answer(against[0], against[1], state.answer_kind, 1e-3, state.choices):
            return Verdict.REJECTED, "two independent readings agree with each other on a different answer"
        if failed:
            return Verdict.INCONCLUSIVE, failed[0].detail
        separate = context.models.independent("generator", "verifier")
        for check in passed:
            if check.name == "formal_model" or (check.name == "second_solution" and separate):
                return Verdict.ACCEPTED, check.detail
        return Verdict.INCONCLUSIVE, "nothing independent confirms the answer"

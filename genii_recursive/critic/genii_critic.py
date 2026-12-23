"""Layer 4, GENII-CRITIC. Looks for specific faults in a solution it did not write.

Findings come from two sides. Rules and failed checks give findings that are certain. A model, asked in another role and
where possible with other weights, gives findings that are opinions: each must quote the solution and may offer a
calculation. A quote that is not there, or a calculation that does not hold, dismisses the finding.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from pydantic import BaseModel, Field

from ..core.answers import AnswerKind
from ..core.cognitive_state import (
    Candidate,
    Critique,
    Issue,
    IssueKind,
    Outcome,
    RunContext,
    Severity,
    VerificationReport,
)
from ..core.problem_representation import ProblemState
from ..verification.logical_verifier import question
from ..verification.mathematical_verifier import arithmetic_claims
from .assumption_analyser import AssumptionAnalyser, solution_text
from .contradiction_detector import ContradictionDetector

_SYSTEM = """You review a solution written by someone else. Your task is to find faults, not to praise and not to
rewrite. Look for contradictions, wrong assumptions, wrong calculations, values or conditions of the problem that were
left out, conclusions that do not follow, and cases that were not considered.
Reply with JSON. `issues` lists at most 3 faults, the worst first. For each:
- kind and severity
- quote: the words of the solution that are wrong, copied exactly
- statement: what is wrong with them, specifically
- calculation: an equation in numbers that shows the fault, such as "15 * 4 == 60"; empty if there is none
- correction: what should be there instead
Use at most 20 words for an entry. If you find no fault, reply with an empty list. Do not invent faults."""


class _Finding(BaseModel):
    kind: IssueKind
    severity: Severity
    quote: str
    statement: str
    calculation: str
    correction: str


class _Review(BaseModel):
    issues: list[_Finding] = Field(max_length=3)


class GeniiCritic:
    def __init__(self, use_model: bool = True, use_rules: bool = True) -> None:
        self.use_model = use_model
        self.use_rules = use_rules
        self.contradictions = ContradictionDetector()
        self.assumptions = AssumptionAnalyser()

    async def criticise(
        self, candidate: Candidate, state: ProblemState, report: VerificationReport | None, context: RunContext,
        conflicts: list[str] | None = None,
    ) -> Critique:  # fmt: skip
        critique = Critique(candidate_id=candidate.id)
        if self.use_rules:
            critique.critics += ["rules", "verifier"]
            critique.issues += self._from_checks(candidate, report, state)
            critique.issues += self.contradictions.issues(candidate, state)
            critique.issues += self.assumptions.issues(candidate, state)
            critique.issues += self._from_conflicts(conflicts or [])
        # A fault that is already proven does not need an opinion on top.
        proven = any(i.severity is Severity.CRITICAL and i.grounded for i in critique.issues)
        if self.use_model and candidate.answer is not None and not proven:
            reviewer = context.models.get("critic").identity
            critique.critics.append(reviewer)
            critique.issues += await self._review(candidate, state, context, reviewer)
        return critique

    @staticmethod
    def _from_checks(candidate: Candidate, report: VerificationReport | None, state: ProblemState) -> list[Issue]:
        if candidate.problem:
            return [Issue(kind=IssueKind.NO_ANSWER, severity=Severity.CRITICAL, statement="It gives no usable answer.",
                          evidence=candidate.problem, source="execution", grounded=True,
                          correction="Put right what stopped it and give an answer in the form asked for.")]  # fmt: skip
        if report is None:
            return []
        found = []
        for check in report.checks:
            if check.outcome is not Outcome.FAIL or check.name == "arithmetic":
                continue  # wrong calculations are reported one by one by the contradiction detector
            if check.basis == "model":
                # What the other reading found is not revealed: a candidate that copies it would confirm nothing.
                found.append(
                    Issue(kind=IssueKind.ALTERNATIVE_EXPLANATION, severity=Severity.MAJOR, source=check.name,
                          statement="An independent solution of the same problem came to a different answer.",
                          evidence=check.detail, correction="Read the problem again, sentence by sentence.")
                )  # fmt: skip
                continue
            certain = check.conclusive or check.name in ("bounds", "static_analysis", "integration")
            correction = f"The recomputed value is {check.expected}." if check.name == "statistic" else ""
            found.append(
                Issue(kind=IssueKind.DATA_INCONSISTENCY if check.name == "constants" else IssueKind.FAILED_CHECK,
                      severity=Severity.CRITICAL if check.conclusive else Severity.MAJOR if certain else Severity.MINOR,
                      statement=f"It fails the check of {check.name.replace('_', ' ')}.", evidence=check.detail,
                      source=check.name, grounded=True, correction=correction)
            )  # fmt: skip
        if report.reason and not report.checks:
            found.append(Issue(kind=IssueKind.NO_ANSWER, severity=Severity.CRITICAL, source="verifier", grounded=True,
                               statement="The answer does not have the form asked for.", evidence=report.reason,
                               correction=f"Answer with a {state.answer_kind.value} only."))  # fmt: skip
        return found

    @staticmethod
    def _from_conflicts(conflicts: list[str]) -> list[Issue]:
        if not conflicts:
            return []
        return [Issue(kind=IssueKind.ALTERNATIVE_EXPLANATION, severity=Severity.MINOR, source="other branches",
                      statement="Other approaches to this problem disagree.",
                      evidence=f"{len(conflicts)} different answers are standing.",
                      correction="Find the step at which the readings of the problem part.")]  # fmt: skip

    async def _review(self, candidate: Candidate, state: ProblemState, context: RunContext, reviewer: str) -> list[Issue]:
        text = candidate.code if candidate.code else candidate.reasoning
        answer = "" if state.answer_kind is AnswerKind.CODE else f"\n\nIts answer: {candidate.answer}"
        user = f"Problem:\n{question(state)}\n\nSolution to review:\n{text[:4000]}{answer}"
        review = await context.ask(
            "critic", "criticism", _Review, _SYSTEM, user, max_tokens=400,
            node_id=candidate.node_id, branch_id=candidate.branch_id,
        )  # fmt: skip
        return [self._examine(f, candidate, reviewer) for f in (review.issues if review else [])]

    @staticmethod
    def _examine(finding: _Finding, candidate: Candidate, reviewer: str) -> Issue:
        """Test the critic too: a finding stands only if what it says about the solution is so."""
        issue = Issue(
            kind=finding.kind, severity=finding.severity, statement=finding.statement,
            evidence=f"“{finding.quote}”" + (f" {finding.calculation}" if finding.calculation else ""),
            correction=finding.correction, source=f"review by {reviewer}",
        )  # fmt: skip
        if not _quoted(finding.quote, solution_text(candidate)):
            issue.status = "dismissed"
            issue.evidence += " (the solution does not say this)"
            return issue
        claims = arithmetic_claims(finding.calculation.replace("==", "="))
        if claims and not all(holds for *_, holds in claims):
            issue.status = "dismissed"
            issue.evidence += " (this calculation is itself wrong)"
        elif claims and any(not holds for *_, holds in arithmetic_claims(finding.quote)):
            issue.grounded = True
        return issue


def _quoted(quote: str, text: str) -> bool:
    def plain(value: str) -> str:
        return re.sub(r"[\s*_`$\\{}()]+", " ", value).strip().lower()

    wanted, inside = plain(quote), plain(text)
    if len(wanted) < 3:
        return False
    if wanted in inside:
        return True
    match = SequenceMatcher(None, inside, wanted, autojunk=False).find_longest_match()
    return match.size >= 0.7 * len(wanted)

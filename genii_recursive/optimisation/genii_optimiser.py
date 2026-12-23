"""Layer 5, GENII-OPTIMISER. Makes S(t+1) from S(t), the critique and the evidence."""

from __future__ import annotations

import re

from ..core.answers import AnswerKind
from ..core.cognitive_state import (
    Branch,
    Candidate,
    Critique,
    Issue,
    IssueKind,
    Outcome,
    RunContext,
    VerificationReport,
)
from ..core.problem_representation import ProblemState
from ..core.reasoning_engine import ReasoningEngine
from ..verification.mathematical_verifier import arithmetic_claims

# Faults that show where the mistake is. The solution can be repaired at that place.
_LOCATED = {
    IssueKind.MATHEMATICAL_ERROR, IssueKind.FAILED_CHECK, IssueKind.NO_ANSWER, IssueKind.DATA_INCONSISTENCY,
    IssueKind.UNSUPPORTED_CONCLUSION, IssueKind.INCORRECT_ASSUMPTION, IssueKind.CONTRADICTION,
}  # fmt: skip


def confirmed_facts(candidate: Candidate, report: VerificationReport) -> list[str]:
    """What has been verified in a solution and must survive its revision."""
    facts = []
    if candidate.method == "model":
        facts += [claim for claim, *_, holds in arithmetic_claims(candidate.reasoning) if holds]
    examples = report.of("examples")
    if examples and 0 < examples.passed < examples.total:
        facts.append(f"{examples.passed} of {examples.total} examples already pass")
    return list(dict.fromkeys(facts))[:8]


class GeniiOptimiser:
    def __init__(self, engine: ReasoningEngine) -> None:
        self.engine = engine

    async def improve(
        self, base: Candidate, critique: Critique, report: VerificationReport, state: ProblemState, branch: Branch,
        context: RunContext, iteration: int, *, ruled_out: list[str], knowledge: str = "",
    ) -> Candidate:  # fmt: skip
        """Repair the solution where the fault can be located, else solve the problem again knowing what is in doubt."""
        issues = critique.open_issues
        located = [i for i in issues if i.grounded and i.kind in _LOCATED]
        notes = [knowledge] if knowledge else []
        repair = bool(located)
        if repair:
            notes.append(self._repair(base, issues, confirmed_facts(base, report), state))
        else:
            # Without a located fault, showing the old solution would only invite the same mistake again.
            notes.append(self._start_again(issues))
        if ruled_out and state.answer_kind is not AnswerKind.CODE:
            notes.append(f"Already shown to be wrong: {', '.join(ruled_out[:5])}.")
        return await self.engine.execute(
            branch.hypothesis, state, context, base.node_id, base.branch_id, iteration, parent_id=base.id,
            notes="\n\n".join(notes), temperature=0.0 if repair else 0.6, seed=iteration, purpose="improvement",
        )  # fmt: skip

    @staticmethod
    def _repair(base: Candidate, issues: list[Issue], confirmed: list[str], state: ProblemState) -> str:
        program = base.code is not None
        previous = base.code if program else base.reasoning
        fence = ("```python\n", "\n```") if program else ("", "")
        lines = ["An earlier solution has faults.", f"Earlier solution:\n{fence[0]}{(previous or '')[:3000]}{fence[1]}"]
        if confirmed:
            lines.append("Confirmed, keep this:\n" + "\n".join(f"- {c}" for c in confirmed))
        lines.append("Faults:\n" + "\n".join(_line(i) for i in issues[:5]))
        if program and state.entry_point:
            lines.append("Give the complete corrected function in one Python code block.")
        elif program:
            lines.append("Give the complete corrected program.")
        else:
            lines.append("Solve the problem again in full, with these faults put right. Redo every step they affect.")
        return "\n\n".join(lines)

    @staticmethod
    def _start_again(issues: list[Issue]) -> str:
        hints = [i for i in issues if i.kind is not IssueKind.ALTERNATIVE_EXPLANATION][:3]
        text = "An earlier attempt at this problem is in doubt. Solve it afresh, reading every sentence carefully."
        if hints:
            text += "\nPay attention to this:\n" + "\n".join(_line(i) for i in hints)
        return text


def _line(issue: Issue) -> str:
    text = f"- {issue.statement} {issue.evidence}"
    if issue.correction:
        text += f" {issue.correction}"
    return re.sub(r"\s+", " ", text)[:600]


def resolve(critique: Critique, after: VerificationReport, revised: Candidate) -> None:
    """Mark the faults that the revised version no longer has."""
    wrong = {re.split(r"[=≈]", c)[0].strip() for c, *_, holds in arithmetic_claims(revised.reasoning) if not holds}
    failed = {c.name for c in after.checks if c.outcome is Outcome.FAIL}
    for issue in critique.open_issues:
        if issue.kind is IssueKind.MATHEMATICAL_ERROR and issue.grounded:
            fixed = not any(issue.evidence.startswith(f"{left} is") for left in wrong)
        elif issue.kind is IssueKind.FAILED_CHECK or issue.source in ("formal_model", "second_solution"):
            fixed = bool(after.checks) and issue.source not in failed
        elif issue.kind is IssueKind.NO_ANSWER:
            fixed = revised.problem is None and revised.answer is not None
        else:
            continue
        if fixed:
            issue.status = "resolved"

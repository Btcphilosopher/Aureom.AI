"""One step of the recursion for one branch: S(t+1) = Optimise(S(t), Critique(S(t)), Evidence).

A new version takes the place of the old one only when evidence favours it. The critic's word is not evidence, so a
right answer survives a mistaken critique. Both versions stay on record either way.
"""

from __future__ import annotations

from ..core.answers import AnswerKind
from ..core.cognitive_state import Candidate, Outcome, Quality, Verdict, VerificationReport
from ..core.problem_representation import ProblemState
from ..hypotheses.hypothesis_ranker import agree

_ORDER = {Verdict.REJECTED: 0, Verdict.INCONCLUSIVE: 1, Verdict.ACCEPTED: 2}


def _passed(report: VerificationReport) -> int:
    return sum(c.passed for c in report.checks if c.conclusive)


def lost_ground(before: VerificationReport, after: VerificationReport) -> str | None:
    """A decisive check the old version passed and the new one fails."""
    for check in before.checks:
        later = after.of(check.name)
        if check.conclusive and check.outcome is Outcome.PASS and later and later.outcome is Outcome.FAIL:
            return check.name.replace("_", " ")
    return None


def judge(
    base: Candidate, revised: Candidate, state: ProblemState, before: VerificationReport, after: VerificationReport,
    old: Quality, new: Quality,
) -> tuple[bool, str]:  # fmt: skip
    """Whether the revision replaces the version it was made from, and why."""
    if revised.problem:
        return False, f"the revision gives no usable answer: {revised.problem}"
    if check := lost_ground(before, after):
        return False, f"the revision fails the check of {check} that the earlier version passed"
    if _ORDER[after.verdict] != _ORDER[before.verdict]:
        better = _ORDER[after.verdict] > _ORDER[before.verdict]
        return better, f"verification: {before.verdict.value} before, {after.verdict.value} after. {after.reason}"
    if after.verdict is Verdict.REJECTED:
        if _passed(after) != _passed(before):
            return _passed(after) > _passed(before), f"it passes {_passed(after)} decisive tests, {_passed(before)} before"
        # Both are wrong. Moving on is better than returning to the same mistake.
        moved = not agree(base, revised, state)
        return moved, "still rejected, but it is a different attempt" if moved else "the same rejected answer again"
    if agree(base, revised, state) and state.answer_kind is not AnswerKind.CODE:
        gain = new.total - old.total
        return gain > 1e-9, f"the same answer, quality {old.total:.2f} to {new.total:.2f}"
    if new.total > old.total + 1e-9:
        return True, f"quality rises from {old.total:.2f} to {new.total:.2f}"
    return False, f"nothing speaks for the revision: quality {old.total:.2f} before, {new.total:.2f} after"

"""GENII-META. Reasons about the reasoning: which approach, how deep, how many branches, and whether to go on.

Each question has an answer that is computed from the problem, the state of the run or measured results. The answers are
part of the run's record.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..core.answers import AnswerKind
from ..core.cognitive_state import Cycle, RunContext, Verdict
from ..core.config import MetaSettings, RecursionSettings
from ..core.problem_representation import Domain, Method, ProblemState
from ..hypotheses.strategies import Strategy
from .compute_allocator import ComputeAllocator
from .strategy_selector import StrategySelector

TOKENS_PER_ATTEMPT = 900


class Finding(BaseModel):
    question: str
    answer: str
    because: str


class Plan(BaseModel):
    """What GENII-META decided before the first attempt."""

    strategies: list[str]
    decompose: bool
    findings: list[Finding] = Field(default_factory=list)


class MetaReasoner:
    def __init__(
        self, selector: StrategySelector, allocator: ComputeAllocator, settings: MetaSettings, recursion: RecursionSettings
    ) -> None:
        self.selector = selector
        self.allocator = allocator
        self.settings = settings
        self.recursion = recursion

    def plan(self, state: ProblemState, context: RunContext, depth: int, max_branches: int | None = None) -> Plan:
        findings = []

        def note(question: str, answer: str, because: str) -> None:
            findings.append(Finding(question=question, answer=answer, because=because))

        wanted = self.allocator.branches(max_branches or self.recursion.max_branches, context.tokens_left, TOKENS_PER_ATTEMPT)
        strategies = self.selector.choose(state, wanted, self.settings.exploration)
        measured = "measured results" if self.selector.active else "defaults; nothing has been measured yet"
        note("Which approaches are appropriate?", ", ".join(s.name for s in strategies),
             "; ".join(f"{s.name} {self.selector.success(s.name, state):.0%}" for s in strategies) + f" ({measured})")  # fmt: skip
        note("Does this problem need mathematical verification?", *self._verification(state))
        if state.dataset:
            rows = len(next(iter(state.dataset.columns.values())))
            note("Are the available data sufficient?", "yes" if rows >= 3 else "no", f"{rows} rows")
        if state.missing:
            note("Is the problem under-specified?", "possibly", "; ".join(state.missing))
        decompose, why = self._decompose(state, depth)
        note("Should the task be decomposed further?", "yes" if decompose else "no", why)
        specialist = {Domain.PROGRAMMING: "code sandbox", Domain.ANALYTICAL: "constraint solver"}.get(state.domain)
        if state.dataset or state.quantities:
            specialist = specialist or "calculation by program or solver"
        note("Is another specialist required?", specialist or "no", f"the domain is {state.domain.value}")
        return Plan(strategies=[s.name for s in strategies], decompose=decompose, findings=findings)

    @staticmethod
    def _verification(state: ProblemState) -> tuple[str, str]:
        if state.answer_kind is AnswerKind.CODE:
            return "no, tests", f"{len(state.examples)} examples are given"
        if state.equations:
            return "yes, by substitution", f"it states {len(state.equations)} equations"
        if state.quantities or {Method.ALGEBRA, Method.ARITHMETIC, Method.CALCULUS} & set(state.methods):
            return "yes, by an independent formal reading", f"it states {len(state.quantities)} quantities"
        return "no, by constraints", "it states no quantities"

    def _decompose(self, state: ProblemState, depth: int) -> tuple[bool, str]:
        """Only a problem that asks for several things, or is long, gains from being taken apart."""
        if depth >= self.recursion.max_depth:
            return False, f"the depth limit of {self.recursion.max_depth} is reached"
        if state.answer_kind is AnswerKind.CODE:
            return False, "a single function is tested as a whole"
        if state.domain is Domain.ANALYTICAL and state.answer_kind in (AnswerKind.CHOICE, AnswerKind.LIST):
            return False, "the clues of a puzzle only decide together"
        words, sentences = len(state.definition.split()), state.definition.count(". ") + 1
        asked = max(len(state.unknown), state.definition.count("?"))
        if words > 90 or asked >= 3 or (words > 60 and len(state.quantities) >= 6):
            return True, f"{words} words, {len(state.quantities)} quantities, {asked} things asked"
        return False, f"{words} words in {sentences} sentences can be handled at once"

    def alternative(self, state: ProblemState, used: set[str]) -> Strategy | None:
        """The most promising approach this problem has not been tried with, if there is one."""
        options = [s for s in self.selector.choose(state, 10) if s.name not in used]
        return options[0] if options else None

    def expected_gain(self, state: ProblemState, cycle: int, accuracy: float) -> float:
        return self.allocator.expected_gain(state.domain.value, cycle, accuracy)

    def review(self, state: ProblemState, cycles: list[Cycle], verdict: Verdict | None, repeated: bool) -> list[Finding]:
        """The questions that can be answered only while the work goes on."""
        findings = []
        latest = cycles[-1]
        if repeated:
            findings.append(Finding(question="Is the current approach appropriate?", answer="no",
                                    because="the same fault came back after it was corrected"))  # fmt: skip
        elif latest.delta is not None and latest.delta <= 0 and verdict is not Verdict.ACCEPTED:
            findings.append(Finding(question="Is the current approach appropriate?", answer="doubtful",
                                    because=f"the last cycle changed quality by {latest.delta:+.3f}"))  # fmt: skip
        return findings

"""The ways of solving a problem. They differ in who does the calculation, so that they do not all fail alike."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..core.answers import AnswerKind
from ..core.problem_representation import Domain, ProblemState

_END = "End with one line: ANSWER: <the answer only>"
_PROGRAM_END = "Print only the final answer, as the last line. Reply with one Python code block and nothing else."


@dataclass(frozen=True)
class Strategy:
    name: str
    method: Literal["model", "sandbox", "solver"]
    domains: frozenset[Domain]
    summary: str
    instruction: str

    def fits(self, state: ProblemState) -> bool:
        if self.domains.isdisjoint({state.domain}) or (self.domains == _CODE) != (state.answer_kind is AnswerKind.CODE):
            return False
        if self.name == "equations":
            return state.answer_kind is AnswerKind.NUMBER and state.dataset is None
        if self.name == "constraints":
            return state.answer_kind in (AnswerKind.CHOICE, AnswerKind.LIST)
        return True


_M, _S, _A = Domain.MATHEMATICS, Domain.SCIENCE, Domain.ANALYTICAL
_CODE = frozenset({Domain.PROGRAMMING})
_REASON = "Solve the problem. Reason in at most 8 short steps and check each calculation.\n"

STRATEGIES: dict[str, Strategy] = {
    s.name: s
    for s in (
        Strategy(
            "direct", "model", frozenset({_M, _S, _A}), "reason step by step to the answer", _REASON + _END,
        ),
        Strategy(
            "program", "sandbox", frozenset({_M, _S, _A}), "write a short program that computes the answer",
            "Write a short Python program that computes the answer to the problem. Put every number of the problem in a "
            "named variable. For puzzles, try all possibilities. The standard library, numpy and sympy are available.\n"
            f"{_PROGRAM_END}",
        ),
        Strategy(
            "equations", "solver", frozenset({_M, _S}), "state the facts as equations and let a solver compute", "",
        ),
        Strategy(
            "constraints", "solver", frozenset({_A}), "state the clues as constraints and let a solver decide", "",
        ),
        Strategy(
            "check_backwards", "model", frozenset({_M}), "estimate, solve, then put the result back into the problem",
            "First estimate how large the answer must be. Then solve the problem in short steps. Then put your result "
            "back into the problem and see whether every statement in it holds. If one does not, correct the result.\n"
            + _END,
        ),
        Strategy(
            "first_principles", "model", frozenset({_S}), "state the law in symbols, then insert values with units",
            "Name the law or definition that applies and write it in symbols. List the given values with their units, "
            "converted to SI units. Insert them and calculate in short steps.\n" + _END,
        ),
        Strategy(
            "elimination", "model", frozenset({_A}), "test every possible answer against every clue",
            "List the possible answers. Test each against every clue in turn and rule out those that contradict one. "
            "Exactly one remains.\n" + _END,
        ),
        Strategy(
            "write_code", "model", _CODE, "write the function directly",
            "Write the Python function the task asks for, with exactly the given name and arguments. Reply with one "
            "Python code block and nothing else.",
        ),
        Strategy(
            "edge_cases_first", "model", _CODE, "list the difficult inputs first, then write code that handles them",
            "First list in one line each the difficult inputs of the task: empty, single, repeated, negative, already "
            "in order. Then write the Python function, with exactly the given name and arguments, so that it handles "
            "all of them. Give the function in one Python code block.",
        ),
        Strategy(
            "trace_examples", "model", _CODE, "work out the rule from the examples, then write it down",
            "Work through each example of the task by hand in one line, to find the exact rule. Then write the Python "
            "function, with exactly the given name and arguments. Give the function in one Python code block.",
        ),
    )
}  # fmt: skip


DATA_FILE = """The data is in the file data.csv in the current folder, with the column names in the first line. Read it with
csv.DictReader."""


def fitting(state: ProblemState) -> list[Strategy]:
    return [s for s in STRATEGIES.values() if s.fits(state)]


def first_choice(state: ProblemState) -> Strategy:
    """What a single pass uses."""
    return STRATEGIES["write_code" if state.answer_kind is AnswerKind.CODE else "direct"]

"""Independent readings of a problem, made without seeing any candidate, and what follows from them.

The verifier model translates the question into formal statements and the solver, not a model, draws the conclusion. It
also solves the question once on its own. Both are made once for a problem and shared by all its candidates.
"""

from __future__ import annotations

import asyncio

from pydantic import BaseModel, Field

from ..core.answers import AnswerKind, answer_key, extract_answer, same_answer
from ..core.cognitive_state import Candidate, Check, Outcome, RunContext
from ..core.problem_representation import Domain, ProblemState
from ..infrastructure.model_adapter import GenerationRequest
from .formal import FormalModel, FormalResult, Symbol


class NumericReading(BaseModel):
    class Unknown(BaseModel):
        name: str
        meaning: str

    symbols: list[Unknown] = Field(max_length=10)
    statements: list[str] = Field(max_length=14)
    target: str

    def model(self) -> FormalModel:
        symbols = [Symbol(name=s.name, meaning=s.meaning) for s in self.symbols]
        return FormalModel(symbols=symbols, statements=self.statements, target=self.target)


class FiniteReading(BaseModel):
    class Choice(BaseModel):
        name: str
        values: list[str] = Field(max_length=12)

    symbols: list[Choice] = Field(max_length=10)
    statements: list[str] = Field(max_length=16)
    target: str

    def model(self) -> FormalModel:
        symbols = [Symbol(name=s.name, values=list(s.values)) for s in self.symbols]
        return FormalModel(symbols=symbols, statements=self.statements, target=self.target)


NUMERIC_READING = """You translate a problem into equations for a solver. You do not solve it and you do no arithmetic.
Reply with JSON:
- symbols: every quantity, with a short name of letters and its meaning
- statements: one equation for each fact, using the numbers exactly as given, for example "start == 48",
  "after_gift == start - start/3", "speed == distance / time"
- target: the symbol or expression that is asked for
Use only + - * / ** ( ) == < > <= >= sqrt pi, numbers and the symbol names."""

FINITE_READING = """You translate a puzzle into constraints for a solver. You do not solve it.
Reply with JSON:
- symbols: every unknown, with a name of letters and all values it could take
- statements: one constraint for each clue
- target: the expression that is asked for
For an order or a position, make one symbol for each person with the positions "1", "2", "3" as values, and state
"all_different(ann, bob, cat)". "Ann is before Bob" is "ann < bob". "Ann is right before Bob" is "bob == ann + 1".
For who tells the truth, make one symbol for each person with the values "true" and "false". A says that B lies:
"a == (not b)". A says that both lie: "a == ((not a) and (not b))".
Use only == != < > + - and or not implies(a, b) all_different(...) abs(...), numbers and the names."""

SOLVE = """Solve the problem. Reason in at most 8 short steps and check each calculation.
End with one line: ANSWER: <the answer only>"""


def question(state: ProblemState) -> str:
    """The problem as a model is asked it, with the form the answer must have."""
    text = state.definition
    if state.dataset:
        text += f"\n\nData:\n{state.dataset.as_text()}"
    if state.choices:
        text += f"\n\nThe answer is one of: {', '.join(state.choices)}."
    if state.unit:
        text += f"\n\nGive the answer in {state.unit}."
    return text


class IndependentReadings:
    """The verifier's own view of one problem."""

    def __init__(self, state: ProblemState, node_id: str) -> None:
        self.state = state
        self.node_id = node_id
        self.formal: FormalModel | None = None
        self.formal_result: FormalResult | None = None
        self.answer: str | None = None
        self._formal: asyncio.Task[None] | None = None
        self._answer: asyncio.Task[None] | None = None

    async def gather(self, context: RunContext) -> None:
        self._formal = self._formal or asyncio.create_task(self._read(context))
        self._answer = self._answer or asyncio.create_task(self._solve(context))
        # A branch that is stopped must not take away what the others are waiting for.
        await asyncio.gather(asyncio.shield(self._formal), asyncio.shield(self._answer))

    async def _read(self, context: RunContext) -> None:
        if self.state.dataset or self.state.answer_kind in (AnswerKind.CODE, AnswerKind.TEXT):
            return
        finite = self.state.domain is Domain.ANALYTICAL and self.state.answer_kind is not AnswerKind.NUMBER
        schema: type[NumericReading | FiniteReading] = FiniteReading if finite else NumericReading
        reading = await context.ask(
            "verifier", "verification", schema, FINITE_READING if finite else NUMERIC_READING, question(self.state),
            max_tokens=500, node_id=self.node_id,
        )  # fmt: skip
        if reading is None:
            return
        try:
            self.formal = reading.model()
        except ValueError:
            return
        self.formal_result = await context.solve(self.formal)

    async def _solve(self, context: RunContext) -> None:
        if self.state.answer_kind is AnswerKind.CODE:
            return
        request = GenerationRequest.ask(SOLVE, question(self.state), max_tokens=600)
        reply = await context.generate("verifier", "verification", request, self.node_id)
        answer = extract_answer(reply.text)
        if answer_key(answer, self.state.answer_kind, self.state.choices) is not None:
            self.answer = answer


class LogicalVerifier:
    async def checks(self, candidate: Candidate, state: ProblemState, context: RunContext, readings: IndependentReadings) -> list[Check]:
        await readings.gather(context)
        found = [self._entailment(candidate, state, readings), self._second_solution(candidate, state, readings)]
        return [f for f in found if f is not None]

    def _entailment(self, candidate: Candidate, state: ProblemState, readings: IndependentReadings) -> Check | None:
        """Whether the answer follows from the question as the verifier formalised it."""
        result = readings.formal_result
        if result is None:
            return None

        def check(outcome: Outcome, detail: str, expected: str | None = None) -> Check:
            return Check(name="formal_model", outcome=outcome, basis="model", detail=detail, expected=expected)

        if result.status == "unsupported":
            return check(Outcome.INCONCLUSIVE, f"the formal reading cannot be decided: {result.detail}")
        if result.status == "none":
            # The premises, not the candidate, are at fault: either the reading or the question contradicts itself.
            return check(Outcome.INCONCLUSIVE, f"the formal reading contradicts itself: {result.detail}")
        matches = [v for v in result.values if self._same(candidate.answer, v, state)]
        if result.status == "several":
            detail = f"the formal reading allows {', '.join(result.values[:5])}"
            return check(Outcome.INCONCLUSIVE if matches else Outcome.FAIL, detail)
        if state.answer_kind is not AnswerKind.NUMBER and not matches and not self._readable(result.values[0], state):
            return check(Outcome.INCONCLUSIVE, f"the formal reading answers in another form: {result.values[0]}")
        if matches:
            return check(Outcome.PASS, "the answer follows from an independent formal reading", result.values[0])
        return check(Outcome.FAIL, "an independent formal reading leads to a different answer", result.values[0])

    @staticmethod
    def _same(answer: str | None, value: str, state: ProblemState) -> bool:
        return same_answer(answer, value, state.answer_kind, max(state.tolerance, 1e-3), state.choices)

    @staticmethod
    def _readable(value: str, state: ProblemState) -> bool:
        return not state.choices or answer_key(value, state.answer_kind, state.choices) is not None

    def _second_solution(self, candidate: Candidate, state: ProblemState, readings: IndependentReadings) -> Check | None:
        if readings.answer is None:
            return None
        same = self._same(candidate.answer, readings.answer, state)
        detail = "the verifier model reached the same answer on its own" if same else (
            "the verifier model reached a different answer on its own"
        )  # fmt: skip
        outcome = Outcome.PASS if same else Outcome.FAIL
        return Check(name="second_solution", outcome=outcome, basis="model", detail=detail, expected=readings.answer)

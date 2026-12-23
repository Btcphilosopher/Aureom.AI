"""Carries out a hypothesis. The model reasons, or writes a program or equations that something else calculates."""

from __future__ import annotations

from ..hypotheses.strategies import DATA_FILE, STRATEGIES, Strategy
from ..infrastructure.model_adapter import GenerationRequest, parse_reply, reply_schema
from ..verification.evidence_verifier import dataset_files
from ..verification.formal import FormalModel
from ..verification.logical_verifier import (
    FINITE_READING,
    NUMERIC_READING,
    FiniteReading,
    NumericReading,
    question,
)
from .answers import AnswerKind, answer_key, extract_answer, extract_code
from .cognitive_state import Candidate, Hypothesis, RunContext
from .problem_representation import ProblemState


class ReasoningEngine:
    def __init__(self, max_answer_tokens: int = 700) -> None:
        self.max_answer_tokens = max_answer_tokens

    async def execute(
        self, hypothesis: Hypothesis, state: ProblemState, context: RunContext, node_id: str, branch_id: str,
        iteration: int = 0, parent_id: str | None = None, notes: str = "", temperature: float = 0.0,
        seed: int = 0, purpose: str = "reasoning",
    ) -> Candidate:  # fmt: skip
        """Produce a candidate. `notes` is added to the question: a plan, known results, or the faults to put right."""
        strategy = STRATEGIES[hypothesis.strategy]
        system, schema = self._instruction(strategy, state)
        request = GenerationRequest.ask(
            system,
            question(state) + (f"\n\n{notes}" if notes else ""),
            max_tokens=self.max_answer_tokens,
            temperature=temperature,
            seed=seed,
            json_schema=reply_schema(schema) if schema else None,
        )
        reply = await context.generate("generator", purpose, request, node_id, branch_id)
        candidate = Candidate(
            node_id=node_id, branch_id=branch_id, iteration=iteration, parent_id=parent_id, strategy=strategy.name,
            method=strategy.method, model=reply.model, reasoning=reply.text, assumptions=hypothesis.assumptions,
        )  # fmt: skip
        if strategy.method == "sandbox":
            await self._run_program(candidate, state, context)
        elif strategy.method == "solver":
            await self._solve(candidate, schema, context)
        elif state.answer_kind is AnswerKind.CODE:
            candidate.code = candidate.answer = extract_code(reply.text)
        else:
            candidate.answer = extract_answer(reply.text)
        if candidate.answer is None and candidate.problem is None:
            cut = reply.finish_reason == "length"
            candidate.problem = "the reply was cut off before an answer" if cut else "the reply states no final answer"
        if candidate.answer_key is None:
            candidate.answer_key = answer_key(candidate.answer, state.answer_kind, state.choices)
        return candidate

    @staticmethod
    def _instruction(strategy: Strategy, state: ProblemState) -> tuple[str, type | None]:
        if strategy.name == "equations":
            return NUMERIC_READING, NumericReading
        if strategy.name == "constraints":
            return FINITE_READING, FiniteReading
        if strategy.method == "sandbox" and state.dataset:
            return f"{strategy.instruction}\n{DATA_FILE}", None
        return strategy.instruction, None

    @staticmethod
    async def _run_program(candidate: Candidate, state: ProblemState, context: RunContext) -> None:
        candidate.code = extract_code(candidate.reasoning)
        if candidate.code is None:
            candidate.problem = "the reply contains no program"
            return
        result = await context.run_code(candidate.code, dataset_files(state.dataset))
        printed = [line for line in result.stdout.splitlines() if line.strip()]
        if result.status == "unavailable":
            candidate.problem = f"the program was not run: {result.stderr}"
        elif result.status != "ok":
            last = result.stderr.strip().splitlines()[-1:] or [result.status.replace("_", " ")]
            candidate.problem = f"the program failed: {last[0][:300]}"
        elif not printed:
            candidate.problem = "the program printed nothing"
        else:
            candidate.answer = extract_answer(printed[-1]) or printed[-1].strip()[:500]

    @staticmethod
    async def _solve(candidate: Candidate, schema: type | None, context: RunContext) -> None:
        assert schema is not None
        reading = parse_reply(candidate.reasoning, schema)
        if reading is None:
            candidate.problem = "the reply is not a formal model"
            return
        model: FormalModel = reading.model()
        candidate.formal = model
        result = await context.solve(model)
        if result.status == "unique":
            candidate.answer = result.values[0]
        elif result.status == "several":
            candidate.problem = f"the statements allow several answers: {', '.join(result.values[:4])}"
        elif result.status == "none":
            candidate.problem = f"the statements contradict each other: {result.detail}"
        else:
            candidate.problem = f"the solver could not decide: {result.detail}"

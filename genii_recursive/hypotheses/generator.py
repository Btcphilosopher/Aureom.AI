"""Layer 3. States several approaches before any is carried out, each with what would show it to be wrong."""

from __future__ import annotations

from pydantic import BaseModel, Field, create_model

from ..core.cognitive_state import Hypothesis, RunContext
from ..core.problem_representation import ProblemState
from .strategies import Strategy

_SYSTEM = """You plan how to solve a problem. You do not solve it, and you never state a result.
For each named approach give:
- proposed_solution: how the approach applies to this problem, in one sentence
- assumptions: what it takes for granted; empty if nothing
- required_evidence: what must be known or calculated
- expected_outcome: what kind of result, with its unit
- weaknesses: where it could go wrong on this problem
- verification_procedure: how the result can be tested afterwards
Use at most 12 words for an entry."""


class _Plan(BaseModel):
    proposed_solution: str
    assumptions: list[str] = Field(max_length=1)
    required_evidence: list[str] = Field(max_length=1)
    expected_outcome: str
    weaknesses: list[str] = Field(max_length=1)
    verification_procedure: str


class HypothesisGenerator:
    async def generate(
        self, state: ProblemState, strategies: list[Strategy], context: RunContext, node_id: str,
        warnings: list[str] | None = None,
    ) -> list[Hypothesis]:  # fmt: skip
        """One hypothesis for each strategy. A strategy the model gave no plan for keeps its general description."""
        schema = create_model("Plans", **{s.name: (_Plan, ...) for s in strategies})  # type: ignore[call-overload]
        lines = [f"- {s.name}: {s.summary}" for s in strategies]
        user = f"Problem:\n{state.definition}\n\nApproaches:\n" + "\n".join(lines)
        if warnings:
            user += "\n\nOn similar problems these failed:\n" + "\n".join(f"- {w}" for w in warnings)
        reply = await context.ask("generator", "hypotheses", schema, _SYSTEM, user, max_tokens=200 * len(strategies), node_id=node_id)
        hypotheses = []
        for strategy in strategies:
            plan: _Plan | None = getattr(reply, strategy.name, None)
            fields = plan.model_dump() if plan else {"proposed_solution": strategy.summary}
            hypotheses.append(Hypothesis(strategy=strategy.name, **fields))
        return hypotheses

"""What a finished run teaches. Decides what may enter verified knowledge, and what has to leave it."""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.answers import same_answer
from ..core.cognitive_state import Candidate, Outcome, Verdict, VerificationReport
from ..core.recursive_controller import NodeRecord, RunRecord


def evidence_of(report: VerificationReport) -> str | None:
    """How a solution was verified. None if it was not, whatever its quality or confidence."""
    if report.verdict is not Verdict.ACCEPTED:
        return None
    decisive = any(c.conclusive and c.basis == "problem" and c.outcome is Outcome.PASS for c in report.checks)
    return "decisive" if decisive else "independent"


def _approach(candidate: Candidate) -> str:
    if candidate.formal:
        return "; ".join(candidate.formal.statements)
    if candidate.method == "sandbox" and candidate.code:
        return candidate.code
    steps = [line.strip() for line in candidate.reasoning.splitlines() if line.strip()]
    return " ".join(line for line in steps if not line.upper().startswith("ANSWER"))


def _correction(node: NodeRecord, best: Candidate) -> str | None:
    """The fault that had to be put right on the way to the solution, if there was one."""
    for step in reversed(node.iterations):
        if step.candidate_id == best.id and step.critique:
            resolved = [i for i in step.critique.issues if i.status == "resolved" and i.grounded]
            if resolved:
                return f"{resolved[0].statement} {resolved[0].evidence}"[:500]
    return None


def learn(session: Session, record: RunRecord, node: NodeRecord, vector: np.ndarray) -> None:
    """Add a verified solution, strengthen the one that is there, or retract one that is refuted."""
    from .reasoning_memory import KnowledgeRow, fingerprint

    if node.state is None or node.best_id is None:
        return
    best = next(c for c in node.candidates if c.id == node.best_id)
    evidence = evidence_of(node.reports[best.id])
    if evidence is None or best.answer is None:
        return
    state = node.state
    key = fingerprint(state.definition)
    known = session.scalar(select(KnowledgeRow).where(KnowledgeRow.fingerprint == key))
    checks = [c.model_dump(mode="json") for c in node.reports[best.id].checks]
    if known is None:
        session.add(
            KnowledgeRow(
                fingerprint=key, domain=state.domain.value, problem=state.definition, answer=best.answer,
                approach=_approach(best), strategy=best.strategy, evidence=evidence, checks=checks,
                correction=_correction(node, best), run_id=record.id, embedding=vector,
            )
        )  # fmt: skip
        return
    if state.entry_point or same_answer(known.answer, best.answer, state.answer_kind, state.tolerance, state.choices):
        known.support += 1
        if evidence == "decisive" and known.evidence != "decisive":
            known.evidence, known.checks = evidence, checks
        return
    # Two verified answers to the same problem cannot both be right.
    known.contradicted += 1
    if evidence == "decisive" and known.evidence != "decisive":
        known.answer, known.approach, known.strategy = best.answer, _approach(best), best.strategy
        known.evidence, known.checks, known.run_id = evidence, checks, record.id
        known.support, known.status = 1, "active"
    elif known.evidence != "decisive":
        known.status = "retracted"

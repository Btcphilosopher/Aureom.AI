"""The whole cycle: a mistake is made, found, put right and verified, and nothing gets worse on the way."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from genii_recursive.core.cognitive_state import BranchState, Stop, Verdict
from genii_recursive.core.config import BudgetSettings
from genii_recursive.core.problem_representation import Problem
from genii_recursive.core.recursive_controller import Profile, Recall
from genii_recursive.tests.conftest import Script, equations

TICKETS = Problem(
    text="A theatre sold 200 tickets for a play and took in 2200 dollars. An adult ticket costs 14 dollars and a child ticket "
    "costs 8 dollars. How many adult tickets were sold?",
    domain="mathematics", answer_kind="number",
)  # fmt: skip
SYSTEM = equations("a + c == 200", "14*a + 8*c == 2200", target="a")
RECURSIVE = Profile(
    name="recursive", representation=False, hypotheses=False, decomposition=False, memory=False, strategies=["direct"], alternatives=False
)
WRONG = "If all were children: 200 * 8 = 1600. The rest: 2200 - 1600 = 600. Each adult adds 14 - 8 = 5. 600 / 5 = 120.\nANSWER: 120"
RIGHT = "If all were children: 200 * 8 = 1600. The rest: 2200 - 1600 = 600. Each adult adds 14 - 8 = 6. 600 / 6 = 100.\nANSWER: 100"


def other(**replies):
    return Script(**({"equations": SYSTEM, "direct": RIGHT, "criticism": {"issues": []}} | replies))


async def test_a_wrong_step_is_found_corrected_and_verified(make_engine):
    generator = Script(direct=WRONG, improvement=RIGHT)
    engine = make_engine(generator, other())
    record = await engine.solve(TICKETS, profile=RECURSIVE)
    root = record.root

    assert record.synthesis.answer == "100"
    assert record.synthesis.verdict is Verdict.ACCEPTED
    assert record.stop is Stop.QUALITY_REACHED
    assert [c.answer for c in root.cycles] == ["120", "100"]
    assert root.cycles[1].delta > 0
    # S(0) is kept, with the fault that was found in it and what became of it.
    first, second = root.iterations
    assert second.base_id == first.candidate_id
    assert second.accepted
    found = [i for i in second.critique.issues if i.grounded]
    assert any("14 - 8" in i.evidence for i in found)
    assert all(i.status == "resolved" for i in found if "14 - 8" in i.evidence)
    # What was right is handed on as confirmed.
    asked = next(r for p, r in generator.asked if p == "improvement").messages[1].content
    assert "Confirmed" in asked
    assert "200 * 8 = 1600" in asked.split("Confirmed")[1]


async def test_the_correct_value_is_not_given_away_by_a_model_reading(make_engine):
    """The verifier's own answer may be wrong. The generator hears that there is doubt, not what to write."""
    generator = Script(direct="I guess.\nANSWER: 120", improvement="I guess again.\nANSWER: 120")
    engine = make_engine(generator, other())
    await engine.solve(TICKETS, profile=RECURSIVE)
    for purpose, request in generator.asked:
        if purpose == "improvement":
            assert "100" not in request.messages[1].content


async def test_a_worse_revision_does_not_replace_the_solution(make_engine):
    generator = Script(direct=RIGHT, improvement=WRONG)
    finding = {
        "kind": "mathematical_error", "severity": "major", "quote": "600 / 6 = 100", "statement": "The division is wrong",
        "calculation": "600 / 6 == 100", "correction": "90",
    }  # fmt: skip
    verifier = other(equations=equations("a == 90", target="a"), direct="ANSWER: 100", criticism={"issues": [finding]})
    engine = make_engine(generator, verifier)
    record = await engine.solve(TICKETS, profile=RECURSIVE)
    assert record.synthesis.answer == "100"
    refused = [i for i in record.root.iterations if not i.accepted]
    assert refused
    assert refused[0].reason


async def test_the_critic_is_not_believed_without_evidence(make_engine):
    """A finding that quotes words the solution does not contain is dismissed."""
    generator = Script(direct=RIGHT, improvement=RIGHT)
    invented = {"kind": "incorrect_assumption", "severity": "critical", "quote": "the theatre has 300 seats and half are empty",
                "statement": "Wrong number of seats", "calculation": "", "correction": ""}  # fmt: skip
    verifier = other(equations=equations("a == 90", target="a"), criticism={"issues": [invented]})
    record = await make_engine(generator, verifier).solve(TICKETS, profile=RECURSIVE)
    issues = [i for c in record.root.iterations if c.critique for i in c.critique.issues if "seats" in i.statement]
    assert issues
    assert all(i.status == "dismissed" for i in issues)


async def test_branches_run_side_by_side_and_weak_ones_are_pruned(make_engine, sandbox_available):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    generator = Script(
        direct="ANSWER: 7",
        program="```python\nprint(next(a for a in range(201) if 14 * a + 8 * (200 - a) == 2200))\n```",
        equations=SYSTEM,
    )
    engine = make_engine(generator, other())
    profile = Profile(name="parallel", representation=False, hypotheses=False, decomposition=False, memory=False,
                      strategies=["direct", "program", "equations"], max_iterations=0)  # fmt: skip
    events: list = []
    record = await engine.solve(TICKETS, profile=profile, listener=events.append)
    states = {b.strategy: b.state for b in record.root.branches}
    assert record.synthesis.answer == "100"
    assert states["program"] is BranchState.ACCEPTED
    assert states["equations"] is BranchState.ACCEPTED
    assert states["direct"] in (BranchState.PRUNED, BranchState.REJECTED)
    # All three had started before the first one ended.
    kinds = [(e.kind, e.data.get("state")) for e in events if e.kind in ("branch", "iteration")]
    assert kinds.index(("iteration", None)) >= 3


async def test_every_event_comes_from_work_that_was_done(make_engine):
    """The dashboard draws these events. Each must have a record behind it."""
    events: list = []
    engine = make_engine(Script(direct=WRONG, improvement=RIGHT), other())
    record = await engine.solve(TICKETS, profile=RECURSIVE, listener=events.append)
    candidates = {c.id for c in record.root.candidates}
    seen = {e.data["candidate"] for e in events if e.kind == "iteration"}
    assert seen == candidates
    finished = [e for e in events if e.kind == "model_call_finished"]
    assert len(finished) == record.usage.model_calls
    assert finished[-1].data["total_tokens"] == record.usage.tokens
    assert sum(record.usage.by_purpose.values()) == record.usage.tokens
    assert [e.sequence for e in events] == list(range(1, len(events) + 1))


async def test_the_best_answer_survives_an_exhausted_budget(make_engine):
    """Three calls pay for the first attempt and its verification, but not for the correction."""
    engine = make_engine(Script(direct=WRONG, improvement=RIGHT), other())
    record = await engine.solve(TICKETS, profile=RECURSIVE, budget=BudgetSettings(max_model_calls=3))
    assert record.usage.model_calls == 3
    assert record.stop is Stop.BUDGET
    assert record.status == "finished"
    assert record.synthesis.answer == "120"
    assert record.synthesis.verdict is not Verdict.ACCEPTED


@pytest.mark.parametrize("limit", [500, 900, 1300, 1700, 2500])
async def test_branches_side_by_side_cannot_overspend_together(make_engine, limit):
    generator = Script(direct="word " * 400 + "ANSWER: 1", equations="word " * 400, improvement="word " * 400)
    record = await make_engine(generator, other(direct="word " * 400)).solve(TICKETS, budget=BudgetSettings(max_tokens=limit))
    assert record.usage.tokens <= limit


async def test_cancelling_ends_a_run_with_what_it_has(make_engine):
    slow = asyncio.Event()

    class Slow:
        identity = "slow"

        async def generate(self, request):
            slow.set()
            await asyncio.sleep(60)

        async def close(self): ...

    engine = make_engine(Script(direct=WRONG), other())
    engine.services.models.adapters["generator"] = Slow()
    run = engine.start(TICKETS, profile=RECURSIVE)
    task = asyncio.create_task(engine.execute(run))
    await slow.wait()
    run.cancel()
    record = await asyncio.wait_for(task, 5)
    assert record.status == "cancelled"
    assert record.stop is Stop.CANCELLED
    assert record.synthesis.answer is None
    assert all(not b.active or b.state is BranchState.ACCEPTED for b in record.root.branches)


async def test_a_run_ends_at_its_time_limit(make_engine):
    class Stuck:
        identity = "stuck"

        async def generate(self, request):
            await asyncio.sleep(60)

        async def close(self): ...

    engine = make_engine(Script(), other())
    engine.services.models.adapters["generator"] = Stuck()
    record = await asyncio.wait_for(engine.solve(TICKETS, profile=RECURSIVE, budget=BudgetSettings(max_seconds=0.3)), 5)
    assert record.stop is Stop.TIMEOUT


async def test_the_answer_says_what_is_not_known(make_engine):
    """Nothing independent confirmed this answer, so it must not be presented as verified."""
    engine = make_engine(Script(direct="ANSWER: 100"), Script(criticism={"issues": []}))
    record = await engine.solve(TICKETS, profile=RECURSIVE)
    synthesis = record.synthesis
    assert synthesis.verdict is Verdict.INCONCLUSIVE
    assert synthesis.uncertainties
    assert not synthesis.calibrated
    assert not any(c.status == "verified" and "answer" in c.statement.lower() for c in synthesis.claims)


@pytest.mark.parametrize("broken", [False, True])
async def test_a_run_is_finished_only_when_its_result_is_stored(make_engine, broken):
    engine = make_engine(Script(direct=RIGHT), other())
    run = engine.start(TICKETS)
    seen = []

    async def store(record):
        seen.append((run.status, record.status, record.synthesis.answer))
        if broken:
            raise ConnectionError("the database is gone")

    engine.memory = AsyncMock()
    engine.memory.recall.return_value = Recall()
    engine.memory.store = store
    record = await engine.execute(run)
    assert seen == [("running", "finished", "100")]
    # A database that fails at the end does not cost the answer, and does not go unnoticed either.
    assert (record.status, record.synthesis.answer) == ("finished", "100")
    assert ("could not be stored" in record.detail) is broken

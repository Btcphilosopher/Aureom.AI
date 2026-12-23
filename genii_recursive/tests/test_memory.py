"""Recursive memory: what was verified is kept apart from what was only believed, and can be taken back."""

from __future__ import annotations

import os
import uuid

import pytest

from genii_recursive.core.config import MemorySettings
from genii_recursive.core.problem_representation import Problem, ProblemRepresenter
from genii_recursive.core.recursive_controller import Profile
from genii_recursive.memory.reasoning_memory import ReasoningMemory
from genii_recursive.memory.retrieval import HashingEmbedder
from genii_recursive.tests.conftest import Script, equations

PROFILE = Profile(name="recursive", representation=False, hypotheses=False, decomposition=False, strategies=["direct"], alternatives=False,
                  max_iterations=1)  # fmt: skip


def apples(start: int, name: str = "Tom") -> Problem:
    text = f"{name} has {start} apples and eats a third of them. How many apples does {name} have left?"
    return Problem(text=text, domain="mathematics", answer_kind="number")


def scripts(start: int, answer: int):
    left = start - start // 3
    return (
        Script(direct=f"{start} / 3 = {start // 3}.\nANSWER: {answer}", improvement=f"ANSWER: {answer}"),
        Script(equations=equations(f"left == {start} - {start}/3", target="left"), direct=f"ANSWER: {left}", criticism={"issues": []}),
    )


@pytest.fixture(params=["sqlite", "postgresql"])
async def memory(request, tmp_path):
    """The same tests for both databases. PostgreSQL is used where GENII_TEST_POSTGRES names one that has pgvector."""
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'memory.db'}"
    else:
        base = os.environ.get("GENII_TEST_POSTGRES")
        if not base:
            pytest.skip("GENII_TEST_POSTGRES is not set")
        import psycopg

        name = f"genii_test_{uuid.uuid4().hex[:10]}"
        with psycopg.connect(base, autocommit=True) as connection:
            connection.execute(f"CREATE DATABASE {name}")
        url = base.rsplit("/", 1)[0].replace("postgresql://", "postgresql+psycopg://") + f"/{name}"
    memory = ReasoningMemory(MemorySettings(url=url))
    yield memory
    await memory.close()
    if request.param == "postgresql":
        with psycopg.connect(base, autocommit=True) as connection:
            connection.execute(f"DROP DATABASE {name}")


async def solve(make_engine, memory, start: int, answer: int, **options):
    return await make_engine(*scripts(start, answer), memory=memory).solve(apples(start, **options), profile=PROFILE)


async def test_a_verified_solution_helps_with_a_similar_problem(make_engine, memory):
    await solve(make_engine, memory, 12, 8)
    generator, verifier = scripts(30, 20)
    record = await make_engine(generator, verifier, memory=memory).solve(apples(30, "Eva"), profile=PROFILE)
    recall = record.root.recall
    assert len(recall.verified) == 1
    asked = next(r for p, r in generator.asked if p == "direct").messages[1].content
    assert "solved and verified" in asked
    assert "12 apples" in asked


async def test_an_unverified_answer_never_becomes_knowledge(make_engine, memory):
    record = await solve(make_engine, memory, 12, 5)
    assert record.synthesis.answer == "5"
    state = ProblemRepresenter().read(apples(30))
    recall = await memory.recall(state)
    assert recall.verified == []
    # It is remembered as something that failed, which is advice for the planning and not a fact.
    assert recall.warnings


async def test_the_same_problem_is_not_given_away_by_memory(make_engine, memory):
    """A problem's own stored answer would make every repetition look solved."""
    await solve(make_engine, memory, 12, 8)
    generator, verifier = scripts(12, 8)
    await make_engine(generator, verifier, memory=memory).solve(apples(12), profile=PROFILE)
    asked = next(r for p, r in generator.asked if p == "direct").messages[1].content
    assert "Answer: 8" not in asked


async def test_two_verified_answers_that_contradict_each_other_are_retracted(make_engine, memory):
    await solve(make_engine, memory, 12, 8)
    assert (await memory.recall(ProblemRepresenter().read(apples(30)))).verified
    # The same problem is "verified" with another answer: the verifier misread it once.
    generator = Script(direct="ANSWER: 4")
    verifier = Script(equations=equations("left == 12/3", target="left"), direct="ANSWER: 4", criticism={"issues": []})
    await make_engine(generator, verifier, memory=memory).solve(apples(12), profile=PROFILE)
    assert (await memory.recall(ProblemRepresenter().read(apples(30)))).verified == []


async def test_every_iteration_can_be_read_back(make_engine, memory):
    record = await solve(make_engine, memory, 12, 5)
    stored = memory.run(record.id)
    assert stored is not None
    assert [i.candidate_id for i in stored.root.iterations] == [i.candidate_id for i in record.root.iterations]
    assert stored.root.iterations[-1].critique is not None
    assert [r.id for r in memory.runs()] == [record.id]


async def test_search_finds_by_meaning_of_the_words(make_engine, memory):
    await solve(make_engine, memory, 12, 8)
    found = await memory.find("how many apples are left after eating a third")
    assert found
    assert "apples" in found[0]["problem"]


async def test_unrelated_problems_are_not_recalled(make_engine, memory):
    await solve(make_engine, memory, 12, 8)
    other = Problem(text="A 12 V battery drives a current through a 4 ohm resistor. What power does it dissipate?", domain="science")
    assert (await memory.recall(ProblemRepresenter().read(other))).verified == []


async def test_similar_texts_have_similar_vectors():
    embedder = HashingEmbedder(384)
    a, b, c = await embedder.embed([apples(12).text, apples(30, "Eva").text, "What is the resistance of a copper wire?"])
    assert float(a @ b) > 0.6 > 0.4 > float(a @ c)

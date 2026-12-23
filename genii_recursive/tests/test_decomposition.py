"""Taking a problem apart, solving the parts in the right order, and putting the results to use."""

from __future__ import annotations

import asyncio

import pytest

from genii_recursive.core.cognitive_state import Verdict
from genii_recursive.core.problem_representation import Problem, ProblemRepresenter
from genii_recursive.core.recursive_controller import Profile
from genii_recursive.decomposition.dependency_graph import DependencyGraph
from genii_recursive.decomposition.problem_tree import NodeState
from genii_recursive.decomposition.task_allocator import TaskAllocator
from genii_recursive.tests.conftest import Script, equations


def test_what_does_not_depend_on_each_other_shares_a_level():
    graph = DependencyGraph(["a", "b", "c", "d"], [("a", "c"), ("b", "c"), ("c", "d")])
    assert [set(level) for level in graph.levels()] == [{"a", "b"}, {"c"}, {"d"}]
    assert len(graph.critical_path()) == 3


def test_a_dependency_that_closes_a_circle_is_refused():
    graph = DependencyGraph(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])
    assert graph.refused == [("c", "a")]
    assert graph.needs("a") == []


async def test_parts_wait_for_what_they_need_and_run_together_otherwise():
    graph = DependencyGraph(["a", "b", "c"], [("a", "c"), ("b", "c")])
    running, together, order = set(), 0, []

    async def solve(key: str) -> bool:
        nonlocal together
        running.add(key)
        together = max(together, len(running))
        await asyncio.sleep(0.01)
        running.remove(key)
        order.append(key)
        return True

    await TaskAllocator(4).run(graph, solve, lambda key: None)
    assert together == 2
    assert order[-1] == "c"


async def test_what_depends_on_a_failure_is_skipped():
    graph = DependencyGraph(["a", "b", "c"], [("a", "b")])
    skipped: list = []

    async def solve(key: str) -> bool:
        return key != "a"

    await TaskAllocator(4).run(graph, solve, skipped.append)
    assert skipped == ["b"]


TEXT = (
    "A shop buys 40 lamps for 12 dollars each and 25 chairs for 30 dollars each. It sells every lamp for 20 dollars and every chair "
    "for 45 dollars. What is the total profit in dollars from the lamps and the chairs together, before any other costs are paid?"
)
PARTS = {
    "parts": [
        {"title": "Lamp profit", "question": "What is the profit on 40 lamps bought for 12 and sold for 20 dollars each?", "needs": []},
        {"title": "Chair profit", "question": "What is the profit on 25 chairs bought for 30 and sold for 45 dollars each?", "needs": []},
        {"title": "Total", "question": "What is the total profit of the lamps and the chairs together?", "needs": [1, 2]},
    ]
}


def answer(request):
    asked = request.messages[1].content.split("\n")[0]
    if asked.startswith("What is the profit on 40"):
        return "20 - 12 = 8. 40 * 8 = 320.\nANSWER: 320"
    if asked.startswith("What is the profit on 25"):
        return "45 - 30 = 15. 25 * 15 = 375.\nANSWER: 375"
    known = "Answer: 320" in request.messages[1].content and "Answer: 375" in request.messages[1].content
    return "320 + 375 = 695.\nANSWER: 695" if known else "ANSWER: 650"


def second_solution(request):
    reply = answer(request)
    return "ANSWER: 695" if "650" in reply else reply


def reading(request):
    asked = request.messages[1].content.split("\n")[0]
    if asked.startswith("What is the profit on 40"):
        return equations("profit == 40 * (20 - 12)", target="profit")
    if asked.startswith("What is the profit on 25"):
        return equations("profit == 25 * (45 - 30)", target="profit")
    return equations("total == 40 * (20 - 12) + 25 * (45 - 30)", target="total")


async def test_a_problem_is_solved_through_its_parts(make_engine, settings):
    settings.recursion.max_branches = 1
    generator = Script(decomposition=PARTS, direct=answer, improvement=answer)
    engine = make_engine(generator, Script(equations=reading, direct=second_solution, criticism={"issues": []}))
    engine.meta.plan = lambda state, context, depth, limit=None: plan(depth)
    record = await engine.solve(Problem(text=TEXT, domain="mathematics", answer_kind="number"), profile=Profile(memory=False))
    parts = {n.node.title: n.node for n in record.nodes.values() if n.node.parent_id}
    assert {t: n.answer for t, n in parts.items() if t != "Total"} == {"Lamp profit": "320", "Chair profit": "375"}
    assert all(n.state is NodeState.SOLVED for t, n in parts.items() if t != "Total")
    assert set(parts["Total"].needs) == {parts["Lamp profit"].id, parts["Chair profit"].id}
    # The parts' results reached the whole, marked as verified.
    final = [r for p, r in generator.asked if p == "direct"][-1].messages[1].content
    assert "Answer: 320 (verified)" in final
    assert record.synthesis.answer == "695"
    assert record.synthesis.verdict is Verdict.ACCEPTED


def plan(depth):
    from genii_recursive.meta.meta_reasoning import Plan

    return Plan(strategies=["direct"], decompose=depth == 0)


@pytest.mark.parametrize(
    ("question", "kept"),
    [
        ("How much do the 40 lamps cost to buy at 12 dollars each?", True),
        ("How much do the 60 lamps cost to buy at 12 dollars each?", False),  # 60 is nowhere in the problem
        (TEXT, False),  # the problem itself is no part of it
    ],
)
async def test_a_part_may_not_invent_numbers_or_repeat_the_whole(make_engine, question, kept):
    from genii_recursive.core.cognitive_state import RunContext
    from genii_recursive.decomposition.problem_tree import Decomposer, ProblemTree

    other = {"title": "Chairs", "question": "What do the 25 chairs cost to buy at 30 dollars each?", "needs": []}
    third = {"title": "Income", "question": "What is the income from selling 40 lamps for 20 dollars?", "needs": []}
    parts = {"parts": [{"title": "Lamps", "question": question, "needs": []}, other, third]}
    engine = make_engine(Script(decomposition=parts))
    tree = ProblemTree(TEXT)
    context = RunContext(engine.scheduler, engine.models, engine.settings.budget)
    await Decomposer(5, 12).decompose(tree, tree.root, ProblemRepresenter().read(Problem(text=TEXT)), context)
    assert (question in [c.text for c in tree.children(tree.root_id)]) is kept

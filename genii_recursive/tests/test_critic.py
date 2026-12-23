"""The critic names faults with evidence, and its own claims are tested too."""

from __future__ import annotations

import pytest

from genii_recursive.core.answers import AnswerKind, extract_answer, extract_code, same_answer
from genii_recursive.core.cognitive_state import Candidate, IssueKind
from genii_recursive.core.problem_representation import Problem, ProblemRepresenter, numbers_grounded, quantities_in
from genii_recursive.critic.assumption_analyser import AssumptionAnalyser
from genii_recursive.critic.contradiction_detector import ContradictionDetector
from genii_recursive.hypotheses.hypothesis_ranker import effective_count


def candidate(reasoning: str, **fields) -> Candidate:
    fields = {"answer": extract_answer(reasoning), "strategy": "direct", "method": "model", "model": "m", "iteration": 0} | fields
    return Candidate(node_id="n", branch_id="b", reasoning=reasoning, **fields)


def state(text: str, **fields):
    return ProblemRepresenter().read(Problem(text=text, **fields))


def test_a_contradiction_between_the_reasoning_and_the_answer_is_found():
    problem = state("How many apples are left of 12 after eating 4?", domain="mathematics")
    issues = ContradictionDetector().issues(candidate("12 - 4 = 9.\nANSWER: 9"), problem)
    wrong = next(i for i in issues if i.kind is IssueKind.MATHEMATICAL_ERROR)
    assert wrong.grounded
    assert "12 - 4" in wrong.evidence


def test_a_condition_that_was_not_used_is_pointed_out():
    problem = state("Tom has 12 apples, eats 4 and buys 7 more. How many apples does Tom have?", domain="mathematics")
    issues = AssumptionAnalyser().issues(candidate("12 - 4 = 8.\nANSWER: 8"), problem)
    assert any("7" in i.statement + i.evidence for i in issues)


def test_the_same_fault_is_recognised_when_it_comes_back():
    problem = state("How many apples are left of 12 after eating 4?", domain="mathematics")
    first, second = (ContradictionDetector().issues(candidate(t), problem) for t in ("12 - 4 = 9.\nANSWER: 9", "So 12 - 4 = 9.\nANSWER: 9"))
    assert {i.fingerprint for i in first} & {i.fingerprint for i in second}


def test_many_answers_of_one_model_are_not_many_witnesses():
    """Ten samples of the same model by the same method count for little more than one."""
    same = [candidate(f"Attempt {i} at it.\nANSWER: 5") for i in range(10)]
    mixed = [candidate("Reasoning.\nANSWER: 5"), candidate("x = 5", method="solver", strategy="equations"),
             candidate("print(5)", method="sandbox", strategy="program", model="other")]  # fmt: skip
    assert effective_count(same) < 1.4
    assert effective_count(mixed) > effective_count(same)


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("ANSWER: 42", "42"),
        ("**ANSWER: 1,250 dollars**", "1,250 dollars"),
        ("So \\boxed{17}", "17"),
        ("ANSWER: 3\nWait, that is wrong.\nANSWER: 4", "4"),
        ("ANSWER: ANSWER: 19", "19"),
        ("**ANSWER:** Answer: Ben", "Ben"),
        ("I do not know", None),
    ],
)
def test_answers_are_read_from_what_models_write(text, answer):
    found = extract_answer(text)
    assert "ANSWER" not in (found or "").upper()
    assert found == answer or (answer and same_answer(found, answer, AnswerKind.NUMBER, 1e-9, None))


def test_of_two_versions_of_a_program_the_later_one_counts():
    text = "```python\ndef f():\n    return 1\n```\nBetter:\n```python\ndef f():\n    return 2\n```"
    space: dict = {}
    exec(extract_code(text), space)  # noqa: S102
    assert space["f"]() == 2


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [("0.5", "1/2", True), ("1,000", "1000", True), ("12.5%", "12.5", True), ("7", "8", False), ("3.14", "3.1416", False)],
)
def test_numbers_are_compared_by_value(a, b, same):
    assert same_answer(a, b, AnswerKind.NUMBER, 1e-4, None) is same


def test_facts_with_invented_numbers_are_not_grounded():
    text = "A train travels 120 km in two hours."
    assert numbers_grounded("It takes 2 hours for 120 km", text)
    assert not numbers_grounded("It stops for 15 minutes", text)
    assert [q.value for q in quantities_in("half a dozen of 30")] != []

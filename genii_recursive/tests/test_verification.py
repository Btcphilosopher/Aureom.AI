"""GENII-VERIFIER: it accepts what the evidence supports, rejects what it refutes, and says when it does not know."""

from __future__ import annotations

import pytest

from genii_recursive.core.answers import AnswerKind, answer_key
from genii_recursive.core.cognitive_state import Candidate, Outcome, RunContext, Verdict
from genii_recursive.core.problem_representation import Dataset, Problem, ProblemRepresenter
from genii_recursive.tests.conftest import Script, equations
from genii_recursive.verification.formal import FormalModel, Symbol, evaluate, solve
from genii_recursive.verification.logical_verifier import IndependentReadings
from genii_recursive.verification.mathematical_verifier import arithmetic_claims
from genii_recursive.verification.units import convert


@pytest.fixture
def verify(make_engine):
    async def run(problem: Problem, answer: str, reasoning: str = "", verifier: Script | None = None, **fields):
        engine = make_engine(Script(), verifier or Script())
        state = ProblemRepresenter().read(problem)
        candidate = Candidate(node_id="n", branch_id="b", iteration=0, strategy="direct", method="model", model="small", answer=answer,
                              reasoning=reasoning or f"ANSWER: {answer}", answer_key=answer_key(answer, state.answer_kind, state.choices),
                              **fields)  # fmt: skip
        context = RunContext(engine.scheduler, engine.models, engine.settings.budget)
        return await engine.verifier.verify(candidate, state, context, IndependentReadings(state, "n"))

    return run


# Mathematics


@pytest.mark.parametrize(("answer", "verdict"), [("5", Verdict.ACCEPTED), ("6", Verdict.REJECTED)])
async def test_an_equation_in_the_question_decides(verify, answer, verdict):
    report = await verify(Problem(text="Solve 3x + 5 = 20 for x.", answer_kind=AnswerKind.NUMBER), answer)
    assert report.verdict is verdict
    assert report.of("equations").conclusive


async def test_a_false_step_is_found_even_if_the_answer_looks_fine(verify):
    problem = Problem(text="What is the sum of 48 and half of 32?", domain="mathematics")
    report = await verify(problem, "64", "32 / 2 = 17. 48 + 16 = 64.\nANSWER: 64")
    arithmetic = report.of("arithmetic")
    assert arithmetic.outcome is Outcome.FAIL
    assert (arithmetic.passed, arithmetic.total) == (1, 2)


@pytest.mark.parametrize(
    "text",
    ["2x + 3 = 7", "f(3) = 9", "7 / 2 = 3 R1", "10 / 3 = 3.33", "15 * 4 = 60 - 10 = 50", "3 / 4 = 75%", "half of 47 = 23", "x = 3, y = 4"],
)
def test_right_or_ambiguous_notation_raises_no_alarm(text):
    assert all(holds for *_, holds in arithmetic_claims(text))


@pytest.mark.parametrize("text", ["14 - 8 = 5. 600 / 5 = 120.", "- 48 / 3 = 17", "So $\\frac{30}{4} = 7$", "**7 * 8 = 54**"])
def test_wrong_calculations_are_found(text):
    assert not all(holds for *_, holds in arithmetic_claims(text))


async def test_one_model_reading_alone_cannot_reject(verify):
    """One reading that disagrees raises doubt. A verifier can be wrong as well."""
    problem = Problem(text="Tom has 12 apples and eats a third. How many apples are left?", domain="mathematics", answer_kind="number")
    report = await verify(problem, "8", verifier=Script(equations=equations("left == 12/3", target="left"), direct="ANSWER: 8"))
    assert report.verdict is not Verdict.REJECTED


async def test_two_readings_that_agree_against_an_answer_reject_it(verify):
    problem = Problem(text="Tom has 12 apples and eats a third. How many apples are left?", domain="mathematics", answer_kind="number")
    reading = equations("left == 12 - 12/3", target="left")
    report = await verify(problem, "4", verifier=Script(equations=reading, direct="ANSWER: 8"))
    assert report.verdict is Verdict.REJECTED


async def test_without_evidence_the_verdict_stays_open(verify):
    problem = Problem(text="Tom has 12 apples and eats a third. How many apples are left?", domain="mathematics", answer_kind="number")
    assert (await verify(problem, "8")).verdict is Verdict.INCONCLUSIVE


async def test_a_unit_of_the_wrong_kind_is_rejected(verify):
    problem = Problem(text="A car drives 100 m in 5 s. What is its speed?", domain="science", answer_kind="number", unit="m/s")
    assert (await verify(problem, "20 kg")).verdict is Verdict.REJECTED
    # 72 is not what was asked for either, but the reason says how to put it right.
    assert "20 m/s" in (await verify(problem, "72 km/h")).reason
    assert convert(72, "km/h", "m/s") == pytest.approx(20)


# Programs

DOUBLE = Problem(text="Write a Python function `twice(x)` that doubles a number.\ntwice(2) -> 4\ntwice(-3) -> -6", domain="programming")


@pytest.mark.parametrize(
    ("code", "verdict"),
    [
        ("def twice(x):\n    return 2 * x", Verdict.ACCEPTED),
        ("def twice(x):\n    return x ** 2", Verdict.REJECTED),
        ("def twice(x):\n    return 2 * y", Verdict.REJECTED),
        ("def twice(x)\n    return 2 * x", Verdict.REJECTED),
        ("def double(x):\n    return 2 * x", Verdict.REJECTED),
        ("def twice(x):\n    while True: pass", Verdict.REJECTED),
    ],
)
async def test_programs_are_judged_by_running_them(verify, sandbox_available, code, verdict):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    assert (await verify(DOUBLE, code, code=code)).verdict is verdict


async def test_a_function_that_remembers_earlier_calls_is_noticed(verify, sandbox_available):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    problem = Problem(text="Write `wrap(x)` that returns a list with x in it.\nwrap(1) -> [1]\nwrap(2) -> [2]", domain="programming")
    code = "def wrap(x, seen=[]):\n    seen.append(x)\n    return seen"
    report = await verify(problem, code, code=code)
    assert report.of("integration").outcome is Outcome.FAIL
    assert report.verdict is Verdict.REJECTED


async def test_without_a_sandbox_programs_are_not_run_and_not_accepted(verify, settings):
    settings.sandbox.backend = "disabled"
    code = "def twice(x):\n    return 2 * x"
    report = await verify(DOUBLE, code, code=code)
    assert report.verdict is not Verdict.ACCEPTED


# Science


async def test_a_statistic_is_recomputed_from_the_data(verify):
    data = Dataset(columns={"dose": [1, 2, 3, 4], "yield": [2.0, 4.5, 6.0, 8.5]})
    problem = Problem(text="What is the mean of yield?", domain="science", answer_kind="number", dataset=data)
    assert (await verify(problem, "5.25")).verdict is Verdict.ACCEPTED
    assert (await verify(problem, "5.5")).verdict is Verdict.REJECTED


# Logic


def test_constraints_have_one_solution_several_or_none():
    people = [Symbol(name=n, values=[1, 2, 3]) for n in ("ann", "bob", "cat")]

    def order(*clues: str):
        return solve(FormalModel(symbols=people, statements=["all_different(ann, bob, cat)", *clues], target="ann"))

    assert order("ann < bob", "bob < cat").values == ["1"]
    assert order("ann < bob").status == "several"
    assert order("ann < bob", "bob < cat", "cat < ann").status == "none"


@pytest.mark.parametrize("attack", ["__import__('os').system('id')", "().__class__", "open('/etc/passwd')", "9**9**9", "a.b", "[1]*10**9"])
def test_formal_statements_cannot_run_code(attack):
    result = solve(FormalModel(symbols=[Symbol(name="a")], statements=[f"a == {attack}"], target="a"))
    assert result.status not in ("unique", "several")
    assert evaluate(attack) is None

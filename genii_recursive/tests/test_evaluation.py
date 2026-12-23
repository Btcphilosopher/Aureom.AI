"""Benchmark, calibration and learned policies. The figures must come out right, or they mean nothing."""

from __future__ import annotations

import json

import numpy as np
import pytest

from genii_recursive.core.problem_representation import Problem, ProblemRepresenter
from genii_recursive.evaluation.bayesian_logistic import fit
from genii_recursive.evaluation.benchmarks import SYSTEMS, Row, Step, interleave, read_rows, run_benchmark
from genii_recursive.evaluation.calibration import CorrectnessModel, brier_score, expected_calibration_error, reliability
from genii_recursive.evaluation.performance_metrics import by_cycle, by_system, sign_test
from genii_recursive.evaluation.tasks import build, programs
from genii_recursive.infrastructure.sandbox import Sandbox
from genii_recursive.meta.strategy_selector import Observation, StrategySelector
from genii_recursive.tests.conftest import Script, purpose_of

# The problems


def test_problems_are_the_same_every_time_and_differ_between_training_and_test():
    assert [t.problem.text for t in build("test", 6)] == [t.problem.text for t in build("test", 6)]
    # A larger benchmark contains the smaller one, so problems can be added later.
    assert {t.id for t in build("test", 4)} <= {t.id for t in build("test", 9)}
    train, test = build("train", 10), build("test", 10)
    assert not {t.problem.text for t in train} & {t.problem.text for t in test}
    assert not {t.family for t in train if t.domain == "programming"} & {t.family for t in test if t.domain == "programming"}


def test_the_engine_never_sees_the_answer():
    for task in build("test", 10):
        shown = task.problem.model_dump_json()
        assert set(json.loads(shown)) == set(Problem.model_fields)
        assert "truth" not in Problem.model_fields
        for hidden in task.hidden:
            assert hidden.call not in shown


async def test_the_reference_answers_are_right_and_wrong_ones_are_not(sandbox_available):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    sandbox = Sandbox()
    for task in build("test", 5):
        assert await task.is_right(task.truth, sandbox), task.id
        assert not await task.is_right("def nothing(): pass" if task.hidden else "nothing", sandbox)
        assert not await task.is_right(None, sandbox)


async def test_a_program_that_only_repeats_the_examples_is_wrong(sandbox_available):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    task = next(t for t in programs() if t.family == "from_roman")
    known = {e.call.split("(")[1][:-1]: e.expected for e in task.problem.examples}
    cheat = f"def from_roman(s):\n    return {{{', '.join(f'{k}: {v}' for k, v in known.items())}}}[s]"
    assert not await task.is_right(cheat, Sandbox())


# The figures


def row(task: str, system: str, *steps: bool, confidence: float = 0.5, accepted: bool | None = None) -> Row:
    return Row(
        task=task, family="f", domain="mathematics", held_out=False, system=system, answer="1", truth="1", right=steps[-1],
        confidence=confidence, accepted=accepted, tokens=100 * len(steps),
        steps=[Step(index=i, right=r, answered=True, tokens=100 * (i + 1)) for i, r in enumerate(steps)],
    )  # fmt: skip


ROWS = [
    row("a", "single", False), row("b", "single", True), row("c", "single", False), row("d", "single", True),
    row("a", "recursive", False, True, accepted=True), row("b", "recursive", True, accepted=True),
    row("c", "recursive", False, False, True, accepted=False), row("d", "recursive", True, False, accepted=True),
]  # fmt: skip


def test_gains_and_losses_are_both_counted():
    single, recursive = by_system(ROWS)
    assert (single.right, recursive.right) == (2, 3)
    assert (recursive.repaired, recursive.lost) == (2, 1)
    assert recursive.error_reduction == pytest.approx(0.5)
    assert (recursive.accepted, recursive.accepted_right) == (3, 2)


def test_the_effect_of_each_cycle_is_told_apart():
    cycles = [c for c in by_cycle(ROWS) if c.system == "recursive"]
    assert [c.accuracy for c in cycles] == [0.5, 0.5, 0.75]
    assert [(c.repaired, c.broken) for c in cycles] == [(0, 0), (1, 1), (1, 0)]
    assert [c.active for c in cycles] == [4, 3, 1]


def test_systems_are_compared_on_the_same_problems_only():
    assert by_system([*ROWS, row("e", "single", True)])[0].problems == 4


def test_a_small_difference_is_not_called_significant():
    assert sign_test(3, 1) > 0.05
    assert sign_test(12, 1) < 0.01
    assert sign_test(0, 0) == 1


def test_calibration_measures_the_gap_between_belief_and_truth():
    assert expected_calibration_error([0.9] * 10, [True] * 9 + [False]) == pytest.approx(0)
    assert expected_calibration_error([0.95] * 10, [True] * 5 + [False] * 5) == pytest.approx(0.45)
    assert brier_score([1, 0], [True, True]) == 0.5
    assert [b.count for b in reliability([0.1, 0.9, 0.95], [False, True, True])] == [1, 2]


# Learning


def test_the_regression_finds_what_made_the_data():
    generator = np.random.default_rng(0)
    x = np.column_stack([np.ones(4000), generator.normal(size=4000)])
    y = generator.random(4000) < 1 / (1 + np.exp(-(x @ np.array([-0.5, 1.5]))))
    posterior = fit(x, y.astype(float), np.zeros(2), 10.0)
    assert posterior.mean == pytest.approx([-0.5, 1.5], abs=0.15)
    few = fit(x[:20], y[:20].astype(float), np.zeros(2), 10.0)
    assert few.covariance[1, 1] > 10 * posterior.covariance[1, 1]


def test_confidence_follows_what_was_measured():
    """A check that passes on wrong answers as often as on right ones must stop raising confidence."""
    rows = [{"bias": 1.0, "formal_model_pass": 1.0}] * 60
    model = CorrectnessModel.fitted(rows, [i % 2 == 0 for i in range(60)], "test")
    before, after = CorrectnessModel.default().probability(rows[0]), model.probability(rows[0])
    assert before > 0.8
    assert after == pytest.approx(0.5, abs=0.08)
    assert model.calibrated


def test_the_strategy_that_worked_is_preferred_where_it_worked(tmp_path):
    maths = ProblemRepresenter().read(Problem(text="Tom has 12 apples and eats 4. How many are left?", domain="mathematics"))
    science = ProblemRepresenter().read(Problem(text="A car drives 100 m in 5 s. How fast is it?", domain="science"))
    selector = StrategySelector(min_observations=10)
    untrained = [s.name for s in selector.choose(maths, 3)]
    for _ in range(25):
        for name, wins in (("equations", True), ("direct", False), ("program", False)):
            selector.observe(Observation(strategy=name, signature=maths.signature, success=wins, label="ground_truth"))
            selector.observe(Observation(strategy=name, signature=science.signature, success=not wins, label="ground_truth"))
    assert selector.choose(maths, 3)[0].name == "equations" != untrained[0]
    assert selector.success("equations", science) < selector.success("direct", science)
    selector.save(tmp_path)
    again = StrategySelector.load(tmp_path, min_observations=10)
    assert again.success("equations", maths) == pytest.approx(selector.success("equations", maths))


# The benchmark itself, with a scripted model


async def test_the_benchmark_runs_resumes_and_writes_its_tables(settings, tmp_path, monkeypatch, sandbox_available):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    from genii_recursive.infrastructure import task_scheduler
    from genii_recursive.infrastructure.model_adapter import ModelRegistry, ScriptedAdapter
    from genii_recursive.infrastructure.task_scheduler import Services

    script = Script(direct="ANSWER: 1", program="```python\nprint(1)\n```", code="```python\ndef f():\n    return 1\n```", other="70")

    def scripted(cls, given):
        return cls(ModelRegistry({"generator": ScriptedAdapter(script, "small")}), Sandbox(given.sandbox))

    monkeypatch.setattr(task_scheduler.Services, "from_settings", classmethod(scripted))
    assert Services.from_settings(settings).models.get("critic").identity == "small"
    folder = tmp_path / "bench"
    options = {"train": 1, "test": 2, "report": lambda line: None}
    summary = json.loads((await run_benchmark(settings, folder, **options)).read_text())
    assert summary["problems"] == 8
    assert [s["system"] for s in summary["systems"]] == SYSTEMS
    asked = len(script.asked)
    # All rows exist already, so nothing is asked again.
    assert len(read_rows(folder / "test.jsonl")) == 8 * len(SYSTEMS)
    await run_benchmark(settings, folder, **options)
    assert len(script.asked) == asked
    assert {"runs.csv", "cycles.csv", "attempts.csv", "summary.json", "learned.json"} <= {p.name for p in folder.iterdir()}
    # Every system starts from the same first attempt, which is generated once.
    texts = [r.model_dump_json() for p, r in script.asked if p == "direct"]
    assert len(texts) == len(set(texts))
    assert purpose_of(script.asked[0][1]) in ("representation", "direct", "other")


def test_an_interrupted_benchmark_stays_balanced():
    order = interleave(build("test", 4))
    assert len({t.domain for t in order[:4]}) == 4

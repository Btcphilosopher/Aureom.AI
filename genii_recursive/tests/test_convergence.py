"""When recursion stops. More cycles are only worth it while they still help."""

from __future__ import annotations

import pytest

from genii_recursive.core.cognitive_state import Cycle, Issue, IssueKind, Quality, Severity, Stop, Verdict
from genii_recursive.core.config import QualityWeights, RecursionSettings
from genii_recursive.meta.compute_allocator import ComputeAllocator
from genii_recursive.optimisation.convergence_monitor import ConvergenceMonitor


def quality(total: float) -> Quality:
    return Quality(accuracy=total, consistency=total, verification=total, completeness=total, knowledge=total, total=total)


def monitor_with(*totals: float, **settings: float) -> ConvergenceMonitor:
    monitor = ConvergenceMonitor(RecursionSettings(**settings))
    previous = None
    for index, total in enumerate(totals):
        delta = None if previous is None else total - previous
        monitor.record(Cycle(index=index, best_id="c", answer="1", quality=total, delta=delta))
        previous = total
    return monitor


def test_it_goes_on_while_quality_rises():
    decision = monitor_with(0.3, 0.45).decide(quality(0.45), Verdict.INCONCLUSIVE, 1, 0.1)
    assert decision.go_on


def test_a_verified_solution_of_enough_quality_ends_it():
    assert monitor_with(0.9).decide(quality(0.9), Verdict.ACCEPTED, 1, 0.1).stop is Stop.QUALITY_REACHED


def test_quality_without_verification_does_not_end_it():
    """High confidence alone is no reason to stop."""
    assert monitor_with(0.95).decide(quality(0.95), Verdict.INCONCLUSIVE, 1, 0.1).go_on


@pytest.mark.parametrize(
    ("monitor", "open_branches", "gain", "stop"),
    [
        (monitor_with(0.3, 0.4, 0.5, max_iterations=2), 1, 0.1, Stop.MAX_ITERATIONS),
        (monitor_with(0.5, 0.503, 0.505), 1, 0.1, Stop.DIMINISHING_RETURNS),
        (monitor_with(0.5, 0.45, 0.4), 1, 0.1, Stop.DIMINISHING_RETURNS),
        (monitor_with(0.5), 0, 0.1, Stop.NOTHING_TO_IMPROVE),
        (monitor_with(0.5), 1, 0.001, Stop.NOT_WORTH_IT),
    ],
)
def test_every_reason_to_stop(monitor, open_branches, gain, stop):
    assert monitor.decide(quality(0.5), Verdict.INCONCLUSIVE, open_branches, gain).stop is stop


def test_one_weak_cycle_is_not_yet_a_plateau():
    assert monitor_with(0.5, 0.505).decide(quality(0.505), Verdict.INCONCLUSIVE, 1, 0.1).go_on


def test_a_mistake_that_keeps_coming_back_ends_it():
    monitor = monitor_with(0.2, 0.4, 0.6, max_iterations=9, max_repeated_errors=1)
    issue = Issue(kind=IssueKind.MATHEMATICAL_ERROR, severity=Severity.MAJOR, statement="Wrong sum", evidence="2 + 2 is 4", source="rules",
                  grounded=True)  # fmt: skip
    assert not monitor.note_issues("a", [issue])
    assert monitor.note_issues("a", [issue.model_copy()])
    assert monitor.decide(quality(0.6), Verdict.INCONCLUSIVE, 1, 0.1).stop is Stop.REPEATED_ERROR


def test_the_weights_of_quality_sum_to_one():
    weights = QualityWeights(accuracy=4, consistency=2, verification=2, completeness=1, knowledge=1)
    assert sum(weights.model_dump().values()) == pytest.approx(1)
    assert weights.accuracy == pytest.approx(0.4)


def test_cycles_that_were_measured_to_break_answers_are_not_worth_it():
    """The allocator learns from outcomes. Where cycles did harm, it expects a loss."""
    helpful, harmful = ComputeAllocator(), ComputeAllocator()
    for _ in range(40):
        helpful.record("mathematics", 1, right_before=False, right_after=True)
        harmful.record("mathematics", 1, right_before=False, right_after=False)
        harmful.record("mathematics", 1, right_before=True, right_after=False)
    before = ComputeAllocator().expected_gain("mathematics", 1, 0.5)
    assert helpful.expected_gain("mathematics", 1, 0.5) > before > 0 > harmful.expected_gain("mathematics", 1, 0.5)
    # The surer the answer, the less there is to win.
    assert helpful.expected_gain("mathematics", 1, 0.95) < helpful.expected_gain("mathematics", 1, 0.5)

import numpy as np
import pytest

from gridfreq.analysis import analyse
from gridfreq.anomaly import runs
from gridfreq.series import NS, FrequencySeries
from gridfreq.synthetic import generate


@pytest.fixture(scope="module", params=[1, 2, 3])
def case(request):
    series, truth = generate(3600, 10.0, seed=request.param)
    return series, truth, analyse(series).events


def overlapping(events, series, injected):
    start, end = series.start_ns + injected.start * NS, series.start_ns + injected.end * NS
    return [e for e in events if e.kind == injected.kind and e.start_ns < end and e.end_ns > start]


def test_every_injected_disturbance_is_found(case):
    series, truth, events = case
    for injected in truth:
        assert overlapping(events, series, injected), f"{injected} was not detected"


def test_nothing_else_is_reported(case):
    series, truth, events = case
    explained = [e for injected in truth for e in overlapping(events, series, injected)]
    # The generator loss also moves the frequency fast enough to count as its own rate event.
    assert [e for e in events if e not in explained] == []


def test_generator_loss_is_critical_and_measured_correctly(case):
    series, truth, events = case
    injected = next(t for t in truth if t.kind == "limit_excursion")
    event = overlapping(events, series, injected)[0]
    assert event.severity == "critical"
    assert event.peak == pytest.approx(injected.peak, abs=0.06)


def test_oscillation_frequency_and_amplitude(case):
    _, _, events = case
    event = next(e for e in events if e.kind == "oscillation")
    assert "0.48 Hz" in event.description
    assert event.peak == pytest.approx(0.03, rel=0.15)


def test_quiet_operation_raises_no_alarm():
    for seed in range(5):
        series, _ = generate(3600, 10.0, seed=seed, events=False)
        assert analyse(series).events == []


def test_severity_depends_on_the_limit_that_was_passed():
    for depth, severity in ((0.3, "warning"), (0.7, "critical")):
        values = np.full(2000, @{nominal})
        values[800:1000] -= depth
        events = analyse(FrequencySeries(0, 10.0, values)).events
        assert next(e for e in events if e.kind == "limit_excursion").severity == severity


def test_runs_joins_neighbours_only_within_reach():
    mask = np.array([0, 1, 1, 0, 1, 0, 0, 0, 1], dtype=bool)
    assert list(runs(mask)) == [(1, 3), (4, 5), (8, 9)]
    assert list(runs(mask, join=1)) == [(1, 5), (8, 9)]
    assert list(runs(np.zeros(4, dtype=bool))) == []

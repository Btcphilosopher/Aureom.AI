"""Evaluation: the objective J, continual-learning metrics, forgetting detection, frozen benchmarks, statistics
(R and Python engines agree), distribution drift and synthetic-data quality control."""

from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from genii_continual.common.config import ObjectiveConfig
from genii_continual.evaluation.forgetting_detector import (
    ForgettingDetector,
    two_proportion_p,
)
from genii_continual.evaluation.learning_metrics import (
    AccuracyMatrix,
    ObjectiveTerms,
    objective,
    pareto_front,
)
from genii_continual.evaluation.retention_benchmarks import BenchmarkSuite
from genii_continual.infrastructure.object_store import LocalObjectStore
from genii_continual.infrastructure.stats_engine import StatsEngine
from genii_continual.learning.tasks import Example, Task
from genii_continual.synthetic.distribution_monitor import DistributionMonitor


def test_objective_formula() -> None:
    w = ObjectiveConfig()
    terms = ObjectiveTerms(retention=0.8, generalisation=0.7, retrieval=0.9, benchmark=0.6, forgetting=0.05, compute=0.5)
    out = objective(terms, w)
    expected = 1 * 0.8 + 1 * 0.7 + 0.5 * 0.9 + 1 * 0.6 - 2 * 0.05 - 0.1 * 0.5
    assert out["J"] == pytest.approx(expected)
    missing = objective(ObjectiveTerms(0.8, float("nan"), 0.9, 0.6, 0.0, 0.0), w)
    assert "generalisation" in missing["missing"] and math.isfinite(missing["J"])


def test_accuracy_matrix_metrics() -> None:
    m = AccuracyMatrix(["a", "b", "c"], baseline={"b": 0.1, "c": 0.2})
    m.add_row("after a", {"a": 0.9, "b": 0.3, "c": 0.2})
    m.add_row("after b", {"a": 0.8, "b": 0.9, "c": 0.4})
    m.add_row("after c", {"a": 0.7, "b": 0.85, "c": 0.9})
    met = m.metrics(["a", "b", "c"])
    assert met["average_accuracy"] == pytest.approx((0.7 + 0.85 + 0.9) / 3)
    assert met["backward_transfer"] == pytest.approx(((0.7 - 0.9) + (0.85 - 0.9)) / 2)
    assert met["forward_transfer"] == pytest.approx(((0.3 - 0.1) + (0.4 - 0.2)) / 2)
    assert met["forgetting_by_task"]["a"] == pytest.approx(0.2)


def test_forgetting_detector_needs_statistical_support() -> None:
    det = ForgettingDetector(tolerance=0.01, alpha=0.05)
    ref = {"f": {"retention": 0.8, "n_retention": 200, "kind": "facts", "probe_train": 0.8}}
    big = {"f": {"retention": 0.6, "n_retention": 200, "kind": "facts", "probe_train": 0.6, "task_id": "f"}}
    small = {"f": {"retention": 0.78, "n_retention": 200, "kind": "facts", "probe_train": 0.78, "task_id": "f"}}
    assert det.compare(ref, big)[0].significant
    regs = det.compare(ref, small)
    assert not regs or not regs[0].significant
    assert two_proportion_p(0.8, 200, 0.6, 200) < 1e-4


def test_pareto_front() -> None:
    pts = [{"ret": 0.9, "cost": 10}, {"ret": 0.8, "cost": 5}, {"ret": 0.7, "cost": 20}]
    assert sorted(pareto_front(pts, ["ret"], ["cost"])) == [0, 1]


def test_benchmark_suite_is_frozen_and_extended(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    hold = [Example(f"q{i} |", f" a{i}", "t1") for i in range(30)]
    t1 = Task("t1", "records", "x", None, None, train=[], holdout=hold)
    suite = BenchmarkSuite(store, per_task=10)
    assert suite.extend([t1]) and suite.version == 1
    first_items = list(suite.items)
    t2 = Task("t2", "records", "y", None, None, holdout=[Example(f"r{i} |", f" b{i}", "t2") for i in range(30)])
    again = BenchmarkSuite(store, per_task=10)
    assert again.items == first_items  # reloaded unchanged
    assert again.extend([t1, t2]) and again.version == 2
    assert again.items[: len(first_items)] == first_items and len(again.items) == 20
    assert not again.extend([t1, t2])  # nothing new: no new version


@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_r_and_python_statistics_agree() -> None:
    r, py = StatsEngine("r"), StatsEngine("python")
    rng = np.random.default_rng(4)
    a = rng.normal(size=80).tolist()
    b = (np.array(a) + 0.3 + rng.normal(scale=0.2, size=80)).tolist()
    cr, cp = r.run("benchmark_compare", {"a": a, "b": b, "bootstrap": 200}), py.run("benchmark_compare", {"a": a, "b": b, "bootstrap": 200})
    assert cr["engine"] == "r" and cr["mean_difference"] == pytest.approx(cp["mean_difference"], rel=1e-9)
    assert cr["t_p"] == pytest.approx(cp["t_p"], rel=1e-6)
    assert cr["wilcoxon_p"] == pytest.approx(cp["wilcoxon_p"], rel=0.05)
    x = list(range(1, 11))
    y = [0.9 - 0.6 * v ** -0.7 for v in x]
    lr, lp = r.run("learning_curve", {"x": x, "y": y}), py.run("learning_curve", {"x": x, "y": y})
    assert lr["best"] == lp["best"] == "power"
    assert lr["fits"]["power"]["asymptote"] == pytest.approx(0.9, abs=0.01)


def test_distribution_monitor_detects_shift() -> None:
    mon = DistributionMonitor(StatsEngine("python"), alpha=0.001)
    rng = np.random.default_rng(0)
    ref = {"x": rng.normal(size=500).tolist(), "y": rng.normal(size=500).tolist()}
    same = {"x": rng.normal(size=500).tolist(), "y": rng.normal(size=500).tolist()}
    shifted = {"x": (rng.normal(size=500) + 1.0).tolist(), "y": rng.normal(size=500).tolist()}
    assert not mon.compare(ref, same).drifted
    assert mon.compare(ref, shifted).drifted == ["x"]


def test_synthetic_quality_control_rejects_fabrications(synthesised: dict[str, Any]) -> None:
    from genii_continual.synthetic.data_generator import programmatic_examples
    from genii_continual.synthetic.quality_control import QualityControl

    rt = synthesised["rt"]
    qc = QualityControl(rt.kg, rt.extractor, DistributionMonitor(rt.stats))
    facts = rt.kg.facts()
    derived = programmatic_examples(facts, seed=1)
    assert derived
    good = qc.check_examples(derived)
    assert good.n_approved >= 0.9 * len(derived)
    water_bp = next(f for f in facts if f["subject"].lower() == "water" and f["relation"] == "boiling_point")
    fabricated = [{"prompt": f"{water_bp['subject']} | boiling point |", "completion": " 250 °C", "origin": "synthetic",
                   "generator": "transformer"}]
    bad = qc.check_examples(fabricated)
    assert bad.n_approved == 0 and bad.reasons

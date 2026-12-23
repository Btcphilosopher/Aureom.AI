"""Continual learning: evaluation isolation, replay, EWC (incl. LoRA), LwF, curriculum, the trainer, and the learning
controller's six steps with gated promotion."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
import torch

from genii_continual.infrastructure.model_adapter import make_model
from genii_continual.learning.curriculum_learning import Curriculum
from genii_continual.learning.elastic_consolidation import EWC
from genii_continual.learning.experience_replay import ReplayBuffer
from genii_continual.learning.incremental_learning import (
    IncrementalTrainer,
    TrainConfig,
)
from genii_continual.learning.knowledge_distillation import LwF
from genii_continual.learning.tasks import (
    EvaluationVault,
    Example,
    LeakageError,
    Task,
    TaskBuilder,
)


def _examples(task: str, n: int, origin: str = "original") -> list[Example]:
    return [Example(f"{task} item {i} |", f" value {i * 7 % 13}", task, origin=origin) for i in range(n)]


def test_replay_keeps_every_task_and_caps_synthetic() -> None:
    buf = ReplayBuffer(capacity=60, max_synthetic_fraction=0.2, seed=1)
    buf.add(_examples("a", 100))
    buf.add(_examples("b", 100))
    buf.add(_examples("c", 40, origin="synthetic"))
    tasks = buf.tasks()
    assert set(tasks) == {"a", "b", "c"} and sum(tasks.values()) <= 60
    sample, weights = buf.sample(40)
    assert len(sample) == 40 and np.all(weights > 0)
    assert sum(e.origin == "synthetic" for e in sample) <= 0.2 * 40 + 1


def test_vault_refuses_evaluation_examples(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    vault = EvaluationVault(rt.db, rt.settings.ingestion.holdout_fraction)
    builder = TaskBuilder(rt.db, rt.store, rt.kg, vault, seed=1)
    from genii_continual.ingestion.pipeline import versions_for_cycle

    version = next(v for v in versions_for_cycle(rt.db, rt.store, synthesised["cycle"].id) if "sensors" in v.name)
    task = builder.build_record_task(version, synthesised["cycle"].id)
    assert task.train and task.holdout
    assert not ({e.key for e in task.train} & {e.key for e in task.holdout})
    vault.check(task.train)  # fine
    with pytest.raises(LeakageError):
        vault.check(task.train[:3] + task.holdout[:1])
    facts = builder.build_fact_task(synthesised["cycle"].id)
    assert facts is not None and facts.probes
    assert {p["split"] for p in facts.probes} == {"train", "holdout"}


def _tiny(rt: Any) -> Any:
    return make_model(rt.settings)


def test_ewc_penalty_with_and_without_lora(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    model = _tiny(rt)
    ex = _examples("a", 32)
    ewc = EWC(lam=10.0, samples=16)
    ewc.consolidate(model, ex)
    assert float(ewc.penalty(model).detach()) == pytest.approx(0.0, abs=1e-8)
    with torch.no_grad():
        for p in model.trainable_parameters():
            p.add_(0.05)
    assert float(ewc.penalty(model).detach()) > 0
    # with LoRA the penalty follows the effective weights W + BA under the same names
    lora_model = _tiny(rt)
    ewc2 = EWC(lam=10.0, samples=16)
    ewc2.consolidate(lora_model, ex)
    lora_model.enable_lora(rank=4, alpha=8.0)
    assert float(ewc2.penalty(lora_model).detach()) == pytest.approx(0.0, abs=1e-6)


def test_lwf_is_zero_against_itself(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    model = _tiny(rt)
    lwf = LwF(temperature=2.0, weight=1.0)
    lwf.start_task(model)
    batch = model.encode(["a |"] * 4, [" b"] * 4)
    model.eval()
    with torch.no_grad():
        logits = model.logits(batch.input_ids)
    assert float(lwf.loss(batch, logits)) == pytest.approx(0.0, abs=1e-5)


def test_curriculum_orders_easy_to_hard() -> None:
    ex = _examples("a", 50)
    scores = np.linspace(1.0, 0.0, 50)  # difficulty: first examples hardest
    cur = Curriculum(ex, scores, kind="linear", start=0.2)
    early = cur.available(0.0)
    assert len(early) == 10 and all(e in ex[-10:] for e in early)  # the easiest fifth comes first
    assert len(cur.available(1.0)) == len(ex)


def test_trainer_learns_and_stays_isolated(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    vault = EvaluationVault(rt.db, rt.settings.ingestion.holdout_fraction)
    model = _tiny(rt)
    task = Task("toy", "records", "toy", None, None, train=_examples("toy", 120), holdout=_examples("toyh", 10))
    cfg = TrainConfig.from_settings(rt.settings, strategies=["replay", "ewc", "curriculum"], steps=40)
    trainer = IncrementalTrainer(model, cfg, vault, ReplayBuffer(200, seed=0), EWC(10.0, samples=16))
    report = trainer.train_task(task)
    assert report.steps == 40 and report.loss_last < report.loss_first
    task2 = Task("toy2", "records", "toy", None, None, train=_examples("other", 80))
    report2 = trainer.train_task(task2, steps=20)
    assert report2.replay_examples > 0 and report2.ewc_penalty >= 0


def test_controller_trains_evaluates_and_gates(synthesised: dict[str, Any], tmp_path: Any) -> None:
    """Training → relearning → evaluation on cycle 1's tasks: the candidate is evaluated against production, J is
    computed, independent validation runs and the decision is recorded."""
    from genii_continual.core.learning_controller import LearningController

    rt = synthesised["rt"]
    cycle = synthesised["cycle"]
    controller = LearningController(rt)
    trained = controller.train(cycle.id)
    assert trained.get("candidate") and trained["trained"]
    relearned = controller.relearn(cycle.id)
    assert relearned["status"] in {"completed", "nothing_to_relearn", "deadline"}
    result = controller.evaluate(cycle.id, compute_seconds=10.0)
    decision = result["decision"]
    assert decision["status"] in {"production", "rejected"}
    assert set(decision["gates"]) == {"no_task_regression", "objective_gain", "independent_validation"}
    assert result["candidate"]["validation"]["checkpoint_hash_ok"]
    assert np.isfinite(result["candidate"]["objective"]["J"])
    row = rt.checkpoints.get(result["candidate"]["id"])
    assert row.status == decision["status"] and row.provenance_json["kind"] in {"training", "relearning"}

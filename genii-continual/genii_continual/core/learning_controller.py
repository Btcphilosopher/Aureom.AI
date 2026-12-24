"""Learning controller: the training, relearning and evaluation stages, and model promotion.

Learning proceeds through six steps each cycle:

1. **select**      – build this cycle's tasks (new dataset versions, newly established facts); measure how novel
                     each is for the production model and allocate training steps accordingly;
2. **order**       – curriculum ordering inside each task (easy to hard by current loss);
3. **learn**       – train the candidate on the new tasks with the configured strategies (replay, EWC, LwF, ...);
4. **consolidate** – replay buffer and EWC anchor updated after every task; LoRA adapters merged;
5. **relearn**     – after measuring forgetting, rehearse the earlier tasks that regressed or are weakest;
6. **validate**    – evaluate candidate and production on every task, the frozen benchmark and memory retrieval;
                     compute the objective J; validate independently; promote only through the gates.

Promotion gates (all must pass; nothing is promoted because it trained):

* no earlier task regresses by more than ``max_task_regression`` with statistical support;
* J(candidate) ≥ J(production) + ``min_objective_gain``;
* independent validation: the candidate is reloaded from its checkpoint file (hash verified) into a fresh model and
  the frozen benchmark is re-scored item by item against production; the candidate must not be significantly
  worse (paired Wilcoxon test in the stats engine).

In ``manual`` promotion mode a candidate that passes waits (``awaiting_approval``) for an operator.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from typing import Any

import numpy as np
from sqlalchemy import select

from ..common.hashing import stable_seed
from ..common.ids import utcnow
from ..common.logging import get_logger
from ..evaluation.forgetting_detector import ForgettingDetector
from ..evaluation.generalisation_tests import generalisation_gap, prompt_robustness
from ..evaluation.learning_metrics import (
    AccuracyMatrix,
    ObjectiveTerms,
    inference_performance,
    loss_to_score,
    objective,
    retention_sample,
    retention_score,
    score_task,
)
from ..evaluation.retention_benchmarks import BenchmarkSuite, bayesian_retention
from ..infrastructure.database import CycleRow, EvaluationRow, ModelVersionRow
from ..ingestion.pipeline import versions_for_cycle
from ..learning.continual_finetuning import PEFT
from ..learning.incremental_learning import IncrementalTrainer, TrainConfig
from ..learning.tasks import EvaluationVault, Example, Task, TaskBuilder
from ..memory.knowledge_graph import Status
from ..optimisation.compute_allocator import (
    allocate_new_tasks,
    allocate_relearning,
    steps_for_time,
)
from .model_state import LearnerState, ModelState

log = get_logger("learning_controller")

MATRIX_KEY = "learning/matrix.json"


class LearningController:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.settings = rt.settings
        self.db = rt.db
        self.store = rt.store
        self.state = ModelState(rt)
        self.vault = EvaluationVault(rt.db, rt.settings.ingestion.holdout_fraction)
        self.builder = TaskBuilder(rt.db, rt.store, rt.kg, self.vault, seed=rt.settings.seed)
        self.detector = ForgettingDetector(tolerance=0.01)

    # ------------------------------------------------------------------------------------------- tasks
    def trained_tasks(self) -> list[str]:
        return list(self.db.get_control("learning.trained_tasks", {"ids": []}).get("ids", []))

    def _mark_trained(self, task_ids: list[str]) -> None:
        ids = self.trained_tasks()
        ids += [t for t in task_ids if t not in ids]
        self.db.set_control("learning.trained_tasks", {"ids": ids})

    def build_tasks(self, cycle_id: str) -> list[Task]:
        """This cycle's tasks, plus tasks built earlier that never finished training (e.g. cut by a deadline)."""
        self.vault.refresh()
        tasks: list[Task] = []
        for version in versions_for_cycle(self.db, self.store, cycle_id):
            task = self.builder.build_record_task(version, cycle_id)
            if task is not None:
                tasks.append(task)
        facts = self.builder.build_fact_task(cycle_id)
        if facts is not None:
            tasks.append(facts)
        trained = set(self.trained_tasks())
        have = {t.id for t in tasks}
        for row in self.builder.tasks():
            if row.id not in trained and row.id not in have:
                try:
                    tasks.append(self.builder.load(row.id))
                except FileNotFoundError:
                    continue
        return tasks

    def all_trained(self) -> list[Task]:
        out = []
        for task_id in self.trained_tasks():
            try:
                out.append(self.builder.load(task_id))
            except FileNotFoundError:
                log.warning("trained task %s has no stored examples", task_id)
        return out

    # ------------------------------------------------------------------------------------------- matrix
    def _matrix(self) -> dict[str, Any]:
        if self.store.exists(MATRIX_KEY):
            return json.loads(self.store.get(MATRIX_KEY))
        return {"tasks": [], "rows": [], "baseline": {}}

    def _matrix_add(self, label: str, trained: str | None, cycle_id: str, scores: dict[str, float],
                    baseline: dict[str, float] | None = None) -> None:
        m = self._matrix()
        for t in scores:
            if t not in m["tasks"]:
                m["tasks"].append(t)
        m["rows"].append({"label": label, "trained": trained, "cycle": cycle_id, "scores": scores})
        m["baseline"].update(baseline or {})
        self.store.put(MATRIX_KEY, json.dumps(m).encode("utf-8"))

    def accuracy_matrix(self) -> tuple[AccuracyMatrix, list[str]]:
        m = self._matrix()
        matrix = AccuracyMatrix(m["tasks"], baseline=m.get("baseline", {}))
        order = []
        for row in m["rows"]:
            if row.get("trained"):
                matrix.add_row(row["label"], row["scores"])
                order.append(row["trained"])
        return matrix, order

    # ------------------------------------------------------------------------------------------- helpers
    def _trainer(self, model: Any, learner: LearnerState, steps: int | None = None) -> IncrementalTrainer:
        cfg = TrainConfig.from_settings(self.settings, steps=steps)
        memory_ok = self.rt.resources.memory_ok
        teacher = None
        if "distillation" in cfg.strategies:
            prod_id = self.state.production_id()
            teacher = self.state.load(prod_id).frozen_copy() if prod_id else None
        return IncrementalTrainer(model, cfg, self.vault, learner.replay, learner.ewc, teacher, learner.sampler,
                                  memory_ok)

    def _seconds_per_step(self) -> float | None:
        """Measured training throughput (exponential moving average over tasks and cycles)."""
        return self.db.get_control("learning.timing", {}).get("seconds_per_step")

    def _record_timing(self, seconds_per_step: float | None = None, **costs: float) -> None:
        """Moving averages of measured costs: seconds per training step, and the fixed costs that follow the steps
        (task_overhead: end-of-task consolidation; finalise: merge, checkpoint and learner-state save), which the
        deadline arithmetic reserves."""
        timing = self.db.get_control("learning.timing", {})
        values = dict(costs)
        if seconds_per_step is not None:
            values["seconds_per_step"] = seconds_per_step
            timing["samples"] = timing.get("samples", 0) + 1
        for key, value in values.items():
            previous = timing.get(key)
            timing[key] = value if previous is None else 0.5 * previous + 0.5 * value
        self.db.set_control("learning.timing", timing)

    def _cost(self, key: str, default: float) -> float:
        return float(self.db.get_control("learning.timing", {}).get(key, default))

    def _synthetic_by_dataset(self, cycle_id: str) -> dict[str | None, list[Example]]:
        """Approved synthetic examples from the previous cycle's expansion stage, grouped by source dataset
        (None: knowledge-derived examples, attached to the fact task)."""
        from ..synthetic.synthetic_validator import SyntheticValidator

        with self.db.session() as s:
            current = s.get(CycleRow, cycle_id)
            previous = s.execute(select(CycleRow).where(CycleRow.number == (current.number - 1 if current else -1))
                                 ).scalars().first()
        if previous is None:
            return {}
        validator = SyntheticValidator(self.settings, self.db, self.store, self.rt.kg, self.rt.extractor,
                                       self.rt.stats)
        from ..ingestion.pipeline import current_versions

        schemas = {v.dataset_id: v.schema for v in current_versions(self.db, self.store)}
        out: dict[str | None, list[Example]] = {}
        for ex in validator.approved_examples(previous.id, "synthetic", schemas):
            out.setdefault(ex.meta.get("source_dataset_id"), []).append(ex)
        return out

    def _score_all(self, model: Any, tasks: list[Task]) -> dict[str, dict[str, Any]]:
        return {t.id: score_task(model, t).to_dict() for t in tasks}

    def _store_scores(self, model_version_id: str, cycle_id: str, scores: dict[str, dict[str, Any]],
                      split_prefix: str = "") -> None:
        with self.db.session() as s:
            for task_id, sc in scores.items():
                for metric in ("retention", "holdout", "retention_loss", "holdout_loss", "probe_train", "probe_holdout"):
                    value = sc.get(metric)
                    if value is None or (isinstance(value, float) and math.isnan(value)):
                        continue
                    n = sc["n_holdout"] if "holdout" in metric else sc["n_retention"]
                    s.add(EvaluationRow(model_version_id=model_version_id, cycle_id=cycle_id, task_id=task_id,
                                        metric=metric, value=float(value), n=int(n),
                                        split=split_prefix + ("holdout" if "holdout" in metric else "retention")))

    def best_ever(self) -> dict[str, float]:
        with self.db.session() as s:
            rows = s.execute(select(EvaluationRow.task_id, EvaluationRow.value, EvaluationRow.model_version_id)
                             .where(EvaluationRow.metric == "retention", EvaluationRow.split == "retention")).all()
            accepted = {r.id for r in s.execute(select(ModelVersionRow).where(
                ModelVersionRow.status.in_(["production", "archived"]))).scalars()}
        out: dict[str, float] = {}
        for task_id, value, mv in rows:
            if mv in accepted:
                out[task_id] = max(out.get(task_id, -1.0), value)
        return out

    # ------------------------------------------------------------------------------------------- training
    def train(self, cycle_id: str, deadline: float | None = None, should_stop: Callable[[], bool] | None = None,
              done: set[str] | None = None, on_unit: Callable[[str, dict[str, Any]], None] | None = None) -> dict[str, Any]:
        started = time.time()
        done = done or set()
        tasks = self.build_tasks(cycle_id)
        if not tasks:
            return {"tasks": 0, "status": "no_new_tasks"}
        production_id = self.state.production_id() or self.state.ensure_baseline()
        resume_id = self.state.candidate_id(cycle_id)
        base_id = resume_id or production_id
        model = self.state.load(base_id)
        learner = self.state.load_learner(base_id)
        pending = [t for t in tasks if f"task:{t.id}" not in done]
        # novelty of each new task for the current model, and the initial model's scores (forward transfer)
        baseline_model = self.state.load(self.state.ensure_baseline())
        before, baseline = {}, {}
        t0 = time.time()
        for t in pending:
            before[t.id] = score_task(model, t)
        for t in pending:
            baseline[t.id] = retention_score(baseline_model, t)
        del baseline_model
        # measured cost of one retention measurement; used to reserve time for the accuracy-matrix rows
        score_cost = (time.time() - t0) / max(1, 3 * len(pending))
        n_known = len(self.trained_tasks())
        lc = self.settings.learning
        total = lc.steps_per_task * len(pending)
        if deadline is not None:
            total = min(total, steps_for_time(deadline - time.time(), self._seconds_per_step(), total))
        allocation = allocate_new_tasks([{"id": t.id, "n_train": len(t.train), "loss": before[t.id].retention_loss}
                                         for t in pending], total, min_steps=max(10, lc.steps_per_task // 8),
                                        well_represented_loss=self.settings.optimisation.well_represented_loss)
        steps_for = {a.task_id: a.steps for a in allocation}
        synthetic = self._synthetic_by_dataset(cycle_id)
        trainer = self._trainer(model, learner)
        reports, trained = [], []
        status = "completed"
        for idx, task in enumerate(pending):
            extra = synthetic.get(None, []) if task.kind == "facts" else synthetic.get(task.dataset_id, [])
            extra = [Example(e.prompt, e.completion, task.id, e.kind, e.record_id, e.origin, e.weight, e.meta)
                     for e in extra]
            # each task gets a share of the remaining stage time proportional to its allocated steps (15% is kept
            # for scoring and checkpointing), so a slow first task cannot consume the whole window
            task_deadline = deadline
            if deadline is not None:
                rest = sum(steps_for.get(t.id, 0) for t in pending[idx:]) or 1
                remaining_tasks = len(pending) - idx
                reserve = (1.0 + self._cost("finalise", 1.5) + self._cost("task_overhead", 0.5) * remaining_tasks
                           + score_cost * sum(n_known + len(trained) + j + 2 for j in range(remaining_tasks)))
                usable = max(0.0, deadline - time.time() - reserve)
                task_deadline = time.time() + usable * 0.9 * steps_for.get(task.id, 0) / rest
            report = trainer.train_task(task, extra, steps=steps_for.get(task.id), deadline=task_deadline,
                                        should_stop=should_stop)
            reports.append(report.to_dict())
            if report.steps:
                self._record_timing((report.seconds - report.overhead_seconds) / report.steps,
                                    task_overhead=report.overhead_seconds)
            stage_over = report.stopped == "paused" or (deadline is not None and time.time() >= deadline)
            if stage_over:
                status = "paused" if report.stopped == "paused" else "deadline"
            if report.steps == 0:
                if stage_over:
                    break
                continue  # no time to learn it at all; it stays pending for the next cycle
            # a task that got fewer steps than planned still counts as learned (the weights saw it); relearning
            # gives weak tasks more steps
            trained.append(task.id)
            known = [t for t in self.all_trained() if t.id not in trained] + [t for t in tasks if t.id in trained]
            if idx + 1 < len(pending):
                known.append(pending[idx + 1])  # scored before it is learned: forward transfer
            self._matrix_add(f"{cycle_id}:{task.id}", task.id, cycle_id,
                             {t.id: retention_score(model, t) for t in known},
                             baseline={task.id: baseline[task.id]})
            if on_unit:
                on_unit(f"task:{task.id}", {"steps": report.steps, "loss_last": report.loss_last})
            if status != "completed":
                break
        if not trained and not resume_id:
            return {"tasks": len(tasks), "trained": 0, "status": status, "reports": reports}
        finalise_started = time.time()
        if model.has_lora():
            PEFT.merge(model)  # EWC entries use canonical names, so they stay valid after merging
        provenance = {"kind": "training", "cycle_id": cycle_id, "parent": base_id, "tasks": trained,
                      "task_manifests": [f"learning/tasks/{t}.json" for t in trained],
                      "strategies": list(lc.strategies), "config_hash": self.settings.config_hash(),
                      "seed": self.settings.seed, "synthetic_examples": sum(r["synthetic_examples"] for r in reports),
                      "synthetic_batches": sorted({e.meta.get("batch_id") for v in synthetic.values() for e in v
                                                   if e.meta.get("batch_id")}),
                      "steps": sum(r["steps"] for r in reports), "allocation": [a.to_dict() for a in allocation]}
        n_updated = sum(p.numel() for p in model.trainable_parameters())
        candidate = self.state.save_candidate(model, cycle_id, production_id, provenance, learner, n_updated)
        self._record_timing(finalise=time.time() - finalise_started)
        self._mark_trained(trained)
        self._store_scores("baseline", cycle_id, {t: {"retention": v, "n_retention": 0, "n_holdout": 0}
                                                  for t, v in baseline.items()}, "baseline_")
        seconds = time.time() - started
        self.db.record_metrics({"training.tasks": len(trained), "training.steps": provenance["steps"],
                                "training.seconds": seconds,
                                "training.loss_last": float(np.mean([r["loss_last"] for r in reports
                                                                     if r["loss_last"] is not None] or [float("nan")])),
                                "training.tokens": sum(r["tokens"] for r in reports),
                                "training.skipped_fraction": float(np.mean([r["sampler"].get("skip_fraction", 0)
                                                                            for r in reports] or [0]))},
                               cycle_id, "training")
        return {"tasks": len(tasks), "trained": trained, "candidate": candidate, "parent": base_id,
                "status": status, "seconds": seconds, "reports": reports,
                "allocation": [a.to_dict() for a in allocation],
                "before": {k: v.to_dict() for k, v in before.items()}, "baseline": baseline,
                "replay": learner.replay.stats(), "ewc": learner.ewc.stats()}

    # ------------------------------------------------------------------------------------------- relearning
    def relearn(self, cycle_id: str, deadline: float | None = None, should_stop: Callable[[], bool] | None = None,
                done: set[str] | None = None, on_unit: Callable[[str, dict[str, Any]], None] | None = None) -> dict[str, Any]:
        started = time.time()
        tasks = self.all_trained()
        if not tasks:
            return {"status": "nothing_learned_yet"}
        production_id = self.state.production_id() or self.state.ensure_baseline()
        base_id = self.state.candidate_id(cycle_id) or production_id
        model = self.state.load(base_id)
        learner = self.state.load_learner(base_id)
        purged = self._purge_invalidated(learner)
        t0 = time.time()
        scores = self._score_all(model, tasks)
        score_cost = (time.time() - t0) / max(1, len(tasks))
        reference = self._score_all(self.state.load(production_id), tasks) if base_id != production_id else scores
        regressions = self.detector.compare(reference, scores, self.best_ever())
        forgetting = {r.task_id: r.drop for r in regressions}
        # tasks the previous daily report named as priorities get at least a small forgetting weight
        for task_id in self.db.get_control("report.priorities", {}).get("relearn", []):
            if task_id in scores:
                forgetting[task_id] = max(forgetting.get(task_id, 0.0), 0.02)
        lc = self.settings.learning
        total = lc.relearning_steps
        if deadline is not None:
            total = min(total, steps_for_time(deadline - time.time(), self._seconds_per_step(), total))
        allocation = allocate_relearning(scores, forgetting, total)
        if not allocation:
            return {"status": "nothing_to_relearn", "scores": scores}
        by_id = {t.id: t for t in tasks}
        mixture: list[Example] = []
        batch = lc.batch_size
        for a in allocation:
            task = by_id[a.task_id]
            n = min(len(task.train), a.steps * batch // 2)
            rng = np.random.default_rng(stable_seed("relearn", cycle_id, task.id))
            idx = rng.choice(len(task.train), size=n, replace=False) if n else []
            mixture += [task.train[i] for i in idx]
        replayed, _ = learner.replay.sample(len(mixture) // 2) if len(learner.replay) else ([], None)
        mixture += replayed
        trainer = self._trainer(model, learner)
        # keep time for re-scoring the rehearsed tasks and writing the checkpoint
        rehearse_deadline = None if deadline is None else \
            deadline - 1.0 - self._cost("finalise", 1.5) - score_cost * len(allocation)
        report = trainer.rehearse(mixture, sum(a.steps for a in allocation), rehearse_deadline, should_stop)
        if model.has_lora():
            PEFT.merge(model)
        after = self._score_all(model, [by_id[a.task_id] for a in allocation])
        provenance = {"kind": "relearning", "cycle_id": cycle_id, "parent": base_id,
                      "targets": [a.to_dict() for a in allocation], "examples": len(mixture),
                      "replayed": len(replayed), "steps": report.steps, "config_hash": self.settings.config_hash()}
        candidate = self.state.save_candidate(model, cycle_id, production_id, provenance, learner,
                                              sum(p.numel() for p in model.trainable_parameters()))
        if on_unit:
            on_unit("relearning", {"steps": report.steps})
        gains = {t: after[t]["retention"] - scores[t]["retention"] for t in after}
        self.db.record_metrics({"relearning.steps": report.steps, "relearning.tasks": len(allocation),
                                "relearning.mean_gain": float(np.mean(list(gains.values()))) if gains else 0.0,
                                "relearning.seconds": time.time() - started}, cycle_id, "relearning")
        return {"status": report.stopped, "candidate": candidate, "targets": [a.to_dict() for a in allocation],
                "regressions": [r.to_dict() for r in regressions], "gains": gains, "purged_from_replay": purged,
                "report": report.to_dict(), "seconds": time.time() - started}

    def _purge_invalidated(self, learner: LearnerState) -> int:
        """Remove replayed fact examples whose fact is no longer trainable (contested, rejected...)."""
        trainable = {f["id"] for f in self.rt.kg.facts(statuses=Status.TRAINABLE)}
        removed = 0
        for task_id, bucket in learner.replay.by_task.items():
            keep = [e for e in bucket if not e.meta.get("fact_id") or e.meta["fact_id"] in trainable]
            removed += len(bucket) - len(keep)
            learner.replay.by_task[task_id] = keep
        return removed

    # ------------------------------------------------------------------------------------------- evaluation
    def _retrieval(self) -> dict[str, Any]:
        """Memory retrieval accuracy: each established fact is queried by its subject and relation (without the
        object) and must be found among the top-5 entries."""
        facts = self.rt.kg.facts(statuses=Status.TRAINABLE)
        if not facts:
            return {"recall_at_k": float("nan"), "n": 0}
        rng = np.random.default_rng(stable_seed("retrieval", len(facts)))
        sample = [facts[i] for i in rng.choice(len(facts), size=min(200, len(facts)), replace=False)]
        probes = [(f"{f['subject']} {f['relation'].replace('_', ' ')}", "fact:" + f["id"]) for f in sample]
        return self.rt.semantic_memory.retrieval_accuracy(probes, k=5)

    def _terms(self, scores: dict[str, dict[str, Any]], previous: set[str], bench: dict[str, Any],
               retrieval: float, best: dict[str, float], compute_fraction: float) -> ObjectiveTerms:
        def mean(values: list[float]) -> float:
            values = [v for v in values if v is not None and not math.isnan(v)]
            return float(np.mean(values)) if values else float("nan")

        old = [t for t in scores if t in previous] or list(scores)
        retention = mean([scores[t]["retention"] for t in old])
        generalisation = mean([scores[t]["holdout"] for t in scores])
        forgetting = mean([max(0.0, best[t] - scores[t]["retention"]) for t in old if t in best]) if best else 0.0
        return ObjectiveTerms(retention, generalisation, retrieval, bench.get("score", float("nan")),
                              0.0 if math.isnan(forgetting) else forgetting, compute_fraction)

    def _independent_validation(self, candidate_id: str, production_id: str, suite: BenchmarkSuite) -> dict[str, Any]:
        """Reload both models from their checkpoint files into fresh adapters (hashes verified on load), score
        every benchmark item separately and test whether the candidate is worse."""
        out: dict[str, Any] = {}
        cand = self.state.load(candidate_id)
        prod = self.state.load(production_id)
        recorded = self.rt.checkpoints.get(candidate_id).param_hash
        out["checkpoint_hash_ok"] = cand.param_hash() == recorded
        items = [i for i in suite.items if i["type"] == "lm"]
        probes = [i for i in suite.items if i["type"] == "probe"]
        a, b = [], []
        if items:
            # per-item score on the same 0..1 scale as probe correctness: 1 - loss / ln(256)
            for model, sink in ((prod, a), (cand, b)):
                ll = model.score([i["prompt"] for i in items], [i["completion"] for i in items])
                sink += [loss_to_score(float(-v)) for v in ll]
        for p in probes:
            for model, sink in ((prod, a), (cand, b)):
                s = model.score([p["prompt"]] * len(p["options"]), p["options"])
                sink.append(float(p["options"][int(np.argmax(s))] == p["answer"]))
        out["n_items"] = len(a)
        if len(a) >= 5:
            cmp = self.rt.stats.run("benchmark_compare", {"a": a, "b": b, "seed": self.settings.seed})
            out["comparison"] = cmp
            p_value = cmp.get("wilcoxon_p", 1.0)
            worse = (cmp.get("mean_difference") or 0.0) < 0 and p_value is not None and p_value < \
                self.settings.learning.promotion.validation_alpha
            out["significantly_worse"] = bool(worse)
        else:
            out["significantly_worse"] = False
            out["comparison"] = {"note": "too few benchmark items"}
        out["passed"] = out["checkpoint_hash_ok"] and not out["significantly_worse"]
        return out

    def evaluate(self, cycle_id: str, compute_seconds: float = 0.0) -> dict[str, Any]:
        started = time.time()
        production_id = self.state.production_id() or self.state.ensure_baseline()
        candidate_id = self.state.candidate_id(cycle_id)
        tasks = self.all_trained()
        if not tasks:
            return {"status": "nothing_learned_yet"}
        this_cycle = {t.id for t in tasks if t.cycle_id == cycle_id}
        previous = set(self.trained_tasks()) - this_cycle
        prod = self.state.load(production_id)
        prod_scores = self._score_all(prod, tasks)
        self._store_scores(production_id, cycle_id, prod_scores)
        suite = BenchmarkSuite(self.store)
        suite.extend(tasks)
        bench_prod = suite.score(prod)
        retrieval = self._retrieval()
        best = self.best_ever()
        weights = self.settings.objective
        budget = weights.compute_budget_seconds
        terms_prod = self._terms(prod_scores, previous, bench_prod, retrieval.get("recall_at_k", float("nan")),
                                 best, 0.0)
        result: dict[str, Any] = {"production": {"id": production_id, "scores": prod_scores, "benchmark": bench_prod,
                                                 "objective": objective(terms_prod, weights)},
                                  "retrieval": retrieval, "benchmark_suite_version": suite.version}
        matrix, order = self.accuracy_matrix()
        result["matrix"] = {**matrix.to_dict(), "metrics": matrix.metrics(order), "order": order}
        if candidate_id is None:
            result["decision"] = {"status": "no_candidate"}
            self._finish_eval(cycle_id, result, started, production_id, None)
            return result
        cand = self.state.load(candidate_id)
        cand_scores = self._score_all(cand, tasks)
        self._store_scores(candidate_id, cycle_id, cand_scores)
        bench_cand = suite.score(cand)
        terms_cand = self._terms(cand_scores, previous, bench_cand, retrieval.get("recall_at_k", float("nan")), best,
                                 compute_seconds / budget if budget else 0.0)
        obj_cand, obj_prod = objective(terms_cand, weights), result["production"]["objective"]
        regressions = self.detector.compare({t: s for t, s in prod_scores.items() if t in previous}, cand_scores)
        blocking = [r for r in regressions if r.significant and r.drop > self.settings.learning.promotion.max_task_regression]
        promo = self.settings.learning.promotion
        validation = self._independent_validation(candidate_id, production_id, suite) \
            if promo.require_independent_validation else {"passed": True, "skipped": True}
        gates = {"no_task_regression": not blocking,
                 "objective_gain": obj_cand["J"] >= obj_prod["J"] + promo.min_objective_gain,
                 "independent_validation": bool(validation["passed"])}
        passed = all(gates.values())
        if passed and promo.mode == "manual":
            status = "awaiting_approval"
        elif passed:
            status = "production"
        else:
            status = "rejected"
        decision = {"status": status, "gates": gates, "J_candidate": obj_cand["J"], "J_production": obj_prod["J"],
                    "blocking_regressions": [r.to_dict() for r in blocking], "mode": promo.mode,
                    "decided_at": utcnow().isoformat(), "production_before": production_id}
        # supporting analyses
        fact_tasks = [t for t in tasks if t.kind == "facts"]
        bayes = {}
        if fact_tasks:
            payload = {}
            for t in fact_tasks:
                c, p = cand_scores[t.id], prod_scores[t.id]
                if c.get("probe_train") is not None and p.get("probe_train") is not None:
                    n = int(c["n_retention"])
                    payload[t.id] = {"successes": round(c["probe_train"] * n), "trials": n,
                                     "previous_successes": round(p["probe_train"] * n), "previous_trials": n}
            if payload:
                bayes = bayesian_retention(self.rt.stats, payload)
        sample = [e for t in tasks for e in retention_sample(t, 8)][:64]
        inference = inference_performance(cand, [e.prompt for e in sample], [e.completion for e in sample],
                                          [p["prompt"] for t in fact_tasks for p in t.probes[:2]][:4])
        result["candidate"] = {"id": candidate_id, "scores": cand_scores, "benchmark": bench_cand,
                               "objective": obj_cand, "validation": validation,
                               "regressions": [r.to_dict() for r in regressions],
                               "generalisation_gap": generalisation_gap(cand_scores),
                               "prompt_robustness": prompt_robustness(cand, fact_tasks),
                               "bayesian_retention": bayes, "inference": inference}
        result["decision"] = decision
        metrics = {"objective": obj_cand, "benchmark": bench_cand, "validation": validation,
                   "retrieval": retrieval, "inference": inference}
        self.rt.checkpoints.set_status(candidate_id, status, decision=decision, metrics=metrics,
                                       objective=obj_cand["J"])
        if status == "production":
            self.state._set(promoted=candidate_id, promoted_cycle=cycle_id)
        else:
            with self.db.session() as s:
                row = s.get(ModelVersionRow, production_id)
                if row is not None and row.objective is None:
                    row.objective = obj_prod["J"]
        self._finish_eval(cycle_id, result, started, production_id, candidate_id)
        return result

    def _finish_eval(self, cycle_id: str, result: dict[str, Any], started: float, production_id: str,
                     candidate_id: str | None) -> None:
        chosen = result.get("candidate", result["production"]) if result.get("decision", {}).get("status") == \
            "production" else result["production"]
        obj = chosen["objective"]
        letters = {"retention": "I", "generalisation": "G", "retrieval": "R", "benchmark": "E", "forgetting": "F",
                   "compute": "C"}
        flat = {f"objective.{letters.get(k, k)}": v for k, v in obj["terms"].items() if v is not None and not
                (isinstance(v, float) and math.isnan(v))}
        flat["objective.J"] = obj["J"]
        if result.get("candidate"):
            flat["objective.J_candidate"] = result["candidate"]["objective"]["J"]
        flat["objective.J_production"] = result["production"]["objective"]["J"]
        mm = result["matrix"]["metrics"]
        for k in ("average_accuracy", "backward_transfer", "forward_transfer", "forgetting"):
            v = mm.get(k)
            if v is not None and not (isinstance(v, float) and math.isnan(v)):
                flat[f"learning.{k}"] = v
        flat["evaluation.seconds"] = time.time() - started
        self.db.record_metrics(flat, cycle_id, "evaluation")
        with self.db.session() as s:
            cycle = s.get(CycleRow, cycle_id)
            if cycle is not None:
                cycle.objective_json = {"J": obj["J"], "terms": obj["terms"], "weights": obj["weights"],
                                        "decision": result.get("decision"), "production": production_id,
                                        "candidate": candidate_id}

    # ------------------------------------------------------------------------------------------- operator actions
    def approve(self, version_id: str, actor: str) -> None:
        row = self.rt.checkpoints.get(version_id)
        if row is None or row.status != "awaiting_approval":
            raise ValueError(f"model version {version_id} is not awaiting approval")
        self.rt.checkpoints.set_status(version_id, "production", decision={**row.decision_json, "approved_by": actor,
                                                                          "approved_at": utcnow().isoformat()})

    def reject(self, version_id: str, actor: str, reason: str = "") -> None:
        row = self.rt.checkpoints.get(version_id)
        if row is None or row.status not in {"awaiting_approval", "candidate"}:
            raise ValueError(f"model version {version_id} cannot be rejected (status {row.status if row else None})")
        self.rt.checkpoints.set_status(version_id, "rejected", decision={**row.decision_json, "rejected_by": actor,
                                                                        "reason": reason})

    def rollback(self, version_id: str, actor: str) -> None:
        self.rt.checkpoints.rollback(version_id, actor)

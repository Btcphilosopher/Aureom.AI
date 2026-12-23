"""Incremental training of a model on a stream of tasks.

``IncrementalTrainer.train_task`` learns one task while protecting what was learned before. The strategies are
composable and selected by name (``learning.strategies``):

==============  =================================================================================================
naive           plain fine-tuning on the new task (the baseline every strategy is compared against)
replay          mixes prioritised, importance-weighted samples of earlier tasks into every batch
ewc             online Elastic Weight Consolidation penalty towards the parameters after the last consolidation
lwf             Learning without Forgetting: distil the pre-task model's predictions on the new inputs
distillation    like lwf, but the teacher is the production model on replayed (old) inputs as well
lora            trains low-rank adapters only (parameter-efficient); merged at consolidation
online          single pass over the task in arrival order with drift-adaptive learning rate (ADWIN)
curriculum      easy-to-hard ordering by current loss with a pacing function
==============  =================================================================================================

Self-supervised learning is the default objective for record tasks (language modelling of the record text);
transfer is the default between cycles (every cycle starts from the production model).

Every batch passes the evaluation vault before it reaches the optimiser. Training stops early when the deadline
passes or the stage is paused (``should_stop``), and reports why.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import torch

from ..common.logging import get_logger
from ..optimisation.training_optimizer import (
    AdaptiveBatchSizer,
    DynamicSampler,
    LRController,
    Precision,
    flat_grad,
    make_optimizer,
)
from .continual_finetuning import PEFT
from .curriculum_learning import Curriculum, difficulty
from .elastic_consolidation import EWC
from .experience_replay import ReplayBuffer
from .knowledge_distillation import LwF, distillation_loss
from .tasks import EvaluationVault, Example, Task

log = get_logger("learning.trainer")

STRATEGIES = ("naive", "replay", "ewc", "lwf", "distillation", "lora", "online", "curriculum")


@dataclass
class TrainConfig:
    strategies: tuple[str, ...] = ("replay", "ewc", "lwf", "curriculum")
    steps: int = 240
    batch_size: int = 24
    lr: float = 2e-3
    weight_decay: float = 0.01
    warmup_steps: int = 20
    replay_ratio: float = 0.4
    max_grad_norm: float = 1.0
    grad_accumulation: int = 1
    mixed_precision: str = "auto"
    gradient_checkpointing: bool = False
    adaptive_batch: bool = True
    max_batch_size: int = 96
    dynamic_sampling: bool = True
    well_represented_loss: float = 0.35
    spot_check: float = 0.1
    curriculum_pacing: str = "root"
    curriculum_start: float = 0.3
    lwf_temperature: float = 2.0
    lwf_weight: float = 0.5
    distillation_temperature: float = 2.0
    distillation_weight: float = 0.7
    lora_rank: int = 8
    lora_alpha: float = 16.0
    lora_targets: list[str] | None = None
    synthetic_fraction: float = 0.2
    seed: int = 0

    @classmethod
    def from_settings(cls, settings: Any, strategies: list[str] | None = None, steps: int | None = None) -> TrainConfig:
        lc, oc = settings.learning, settings.optimisation
        targets = lc.model.hf_lora_targets if lc.model.adapter == "huggingface" else None
        return cls(strategies=tuple(strategies or lc.strategies), steps=steps or lc.steps_per_task,
                   batch_size=lc.batch_size, lr=lc.learning_rate, weight_decay=lc.weight_decay,
                   warmup_steps=lc.warmup_steps, replay_ratio=lc.replay.ratio, max_grad_norm=oc.max_grad_norm,
                   grad_accumulation=oc.gradient_accumulation, mixed_precision=oc.mixed_precision,
                   gradient_checkpointing=oc.gradient_checkpointing, adaptive_batch=oc.adaptive_batch,
                   max_batch_size=oc.max_batch_size, dynamic_sampling=oc.dynamic_sampling,
                   well_represented_loss=oc.well_represented_loss, spot_check=oc.respot_check_fraction,
                   curriculum_pacing=lc.curriculum.pacing, curriculum_start=lc.curriculum.start_fraction,
                   lwf_temperature=lc.lwf.temperature, lwf_weight=lc.lwf.weight,
                   distillation_temperature=lc.distillation.temperature, distillation_weight=lc.distillation.weight,
                   lora_rank=lc.lora.rank, lora_alpha=lc.lora.alpha, lora_targets=targets,
                   synthetic_fraction=settings.synthetic.max_training_fraction, seed=settings.seed)


@dataclass
class TrainReport:
    task_id: str
    strategies: list[str]
    steps: int = 0
    examples: int = 0
    replay_examples: int = 0
    synthetic_examples: int = 0
    tokens: int = 0
    seconds: float = 0.0
    overhead_seconds: float = 0.0  # end-of-task consolidation (replay admission, EWC Fisher), after the steps
    loss_first: float | None = None
    loss_last: float | None = None
    curve: list[tuple[int, float]] = field(default_factory=list)
    ewc_penalty: float = 0.0
    lwf_loss: float = 0.0
    lr_reductions: int = 0
    batch_sizes: list[int] = field(default_factory=list)
    precision: str = "fp32"
    gradient_checkpointing: bool = False
    trainable_parameters: int = 0
    total_parameters: int = 0
    sampler: dict[str, Any] = field(default_factory=dict)
    drift_events: int = 0
    stopped: str = "completed"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DriftMonitor:
    """ADWIN change detection on the training loss stream (River). A detected increase signals new material the
    model handles badly; the trainer responds by raising the learning rate for a while and replaying more."""

    def __init__(self, delta: float = 0.002) -> None:
        try:
            from river import drift

            self.detector = drift.ADWIN(delta=delta)
        except ImportError:  # pragma: no cover - river is a declared dependency
            self.detector = None
        self.events = 0
        self.mean: float | None = None

    def update(self, loss: float) -> bool:
        if self.detector is None:
            return False
        before = self.detector.estimation if self.mean is not None else loss
        self.detector.update(loss)
        self.mean = self.detector.estimation
        if self.detector.drift_detected and self.mean > before:
            self.events += 1
            return True
        return False


class IncrementalTrainer:
    def __init__(self, adapter: Any, config: TrainConfig, vault: EvaluationVault | None = None,
                 replay: ReplayBuffer | None = None, ewc: EWC | None = None, teacher: Any | None = None,
                 sampler: DynamicSampler | None = None, memory_ok: Callable[[], bool] | None = None) -> None:
        unknown = set(config.strategies) - set(STRATEGIES)
        if unknown:
            raise ValueError(f"unknown strategies {sorted(unknown)}")
        self.adapter = adapter
        self.cfg = config
        self.vault = vault
        self.strategies = set(config.strategies)
        # a strategy that is not configured is not applied, even when its state object is supplied
        self.replay = (replay if replay is not None else ReplayBuffer(seed=config.seed)) \
            if "replay" in self.strategies else None
        self.ewc = (ewc if ewc is not None else EWC()) if "ewc" in self.strategies else None
        self.lwf = LwF(config.lwf_temperature, config.lwf_weight) if "lwf" in self.strategies else None
        self.teacher = teacher if "distillation" in self.strategies else None
        self.sampler = sampler or DynamicSampler(config.well_represented_loss, config.spot_check,
                                                 enabled=config.dynamic_sampling, seed=config.seed)
        self.memory_ok = memory_ok or (lambda: True)
        self.peft = PEFT(config.lora_rank, config.lora_alpha, config.lora_targets) if "lora" in self.strategies else None
        self.rng = random.Random(config.seed)
        self.precision = Precision(config.mixed_precision, adapter.device)
        adapter.set_gradient_checkpointing(config.gradient_checkpointing)

    # ------------------------------------------------------------------------------------------- helpers
    def _check(self, batch: list[Example]) -> None:
        if self.vault is not None:
            self.vault.check(batch)

    def _loss(self, examples: list[Example], weights: np.ndarray) -> tuple[torch.Tensor, torch.Tensor, dict[str, float]]:
        batch = self.adapter.encode([e.prompt for e in examples], [e.completion for e in examples])
        with self.precision.autocast():
            logits = self.adapter.logits(batch.input_ids)
        per = self.adapter.per_example_loss(batch, logits)
        w = torch.tensor(weights, dtype=per.dtype, device=per.device)
        loss = (per * w).sum() / w.sum().clamp_min(1e-9)
        parts: dict[str, float] = {}
        aux = self.adapter.aux_loss()
        if aux.requires_grad or float(aux) != 0.0:
            loss = loss + 0.01 * aux
        if self.ewc is not None and self.ewc.active:
            pen = self.ewc.penalty(self.adapter)
            loss = loss + pen
            parts["ewc"] = float(pen.detach())
        if self.lwf is not None and self.lwf.teacher is not None:
            lwf = self.lwf.loss(batch, logits)
            loss = loss + lwf
            parts["lwf"] = float(lwf.detach())
        if self.teacher is not None:
            with torch.no_grad():
                t_logits = self.teacher.logits(batch.input_ids)
            kd = self.cfg.distillation_weight * distillation_loss(logits, t_logits, batch.loss_mask,
                                                                  self.cfg.distillation_temperature)
            loss = loss + kd
            parts["distillation"] = float(kd.detach())
        tokens = float(batch.loss_mask.sum())
        parts["tokens"] = tokens
        return loss, per.detach(), parts

    # ------------------------------------------------------------------------------------------- training
    def train_task(self, task: Task, extra: list[Example] | None = None, steps: int | None = None,
                   deadline: float | None = None, should_stop: Callable[[], bool] | None = None,
                   consolidate: bool = True) -> TrainReport:
        """Learn ``task.train`` (plus approved ``extra`` examples, e.g. synthetic data, capped at
        ``synthetic_fraction`` of the examples)."""
        cfg = self.cfg
        steps = steps if steps is not None else cfg.steps
        started = time.time()
        report = TrainReport(task.id, sorted(self.strategies), precision=self.precision.name,
                             gradient_checkpointing=cfg.gradient_checkpointing)
        examples = list(task.train)
        synthetic = [e for e in (extra or []) if e.origin == "synthetic"]
        cap = int(cfg.synthetic_fraction * len(examples) / max(1e-9, 1 - cfg.synthetic_fraction))
        examples += synthetic[:cap] + [e for e in (extra or []) if e.origin != "synthetic"]
        report.synthetic_examples = min(len(synthetic), cap)
        if not examples:
            report.stopped = "no_examples"
            return report
        self._check(examples)
        if self.peft is not None:
            peft = self.peft.prepare(self.adapter)
            log.info("LoRA: %d trainable of %d parameters", peft.trainable_parameters, peft.total_parameters)
        report.trainable_parameters = self.adapter.n_trainable()
        report.total_parameters = self.adapter.n_parameters()
        if self.lwf is not None:
            self.lwf.start_task(self.adapter)
        curriculum = None
        if "curriculum" in self.strategies and "online" not in self.strategies:
            curriculum = Curriculum(examples, difficulty(self.adapter, examples), cfg.curriculum_pacing,
                                    cfg.curriculum_start, cfg.seed)
        online = "online" in self.strategies
        if online:
            order = sorted(examples, key=lambda e: (e.meta.get("date") or "", e.record_id or ""))
            steps = max(1, math.ceil(len(order) / max(1, cfg.batch_size)))
        drift = DriftMonitor() if online else None
        params = self.adapter.trainable_parameters()
        opt = make_optimizer(params, cfg.lr, cfg.weight_decay)
        sched = LRController(cfg.lr, steps, min(cfg.warmup_steps, max(1, steps // 5)))
        sizer = AdaptiveBatchSizer(cfg.batch_size, cfg.max_batch_size, enabled=cfg.adaptive_batch and not online)
        boost = 0
        self.adapter.train()
        ewc_sum = lwf_sum = 0.0
        for step in range(steps):
            if should_stop is not None and should_stop():
                report.stopped = "paused"
                break
            if deadline is not None and time.time() > deadline:
                report.stopped = "deadline"
                break
            batch_size = sizer.batch
            report.batch_sizes.append(batch_size)
            if self.replay is not None and len(self.replay) and self.replay.tasks().keys() - {task.id}:
                n_replay = int(round(batch_size * cfg.replay_ratio))
            else:
                n_replay = 0
            n_new = batch_size - n_replay
            if online:
                new = order[step * cfg.batch_size:(step + 1) * cfg.batch_size]
            else:
                progress = step / max(1, steps - 1)
                pool_draw = curriculum.sample(n_new * 2, progress) if curriculum else [
                    examples[self.rng.randrange(len(examples))] for _ in range(n_new * 2)]
                new = self.sampler.filter(pool_draw)[:n_new] or pool_draw[:n_new]
            old, iw = (self.replay.sample(n_replay, exclude_task=task.id) if n_replay else ([], np.zeros(0)))
            batch = new + old
            self._check(batch)
            weights = np.concatenate([np.array([e.weight for e in new], dtype=np.float32),
                                      iw * np.array([e.weight for e in old], dtype=np.float32)]) if old else \
                np.array([e.weight for e in new], dtype=np.float32)
            lr = sched.apply(opt, step)
            if boost:
                for group in opt.param_groups:
                    group["lr"] = lr * 2.0
                boost -= 1
            opt.zero_grad(set_to_none=True)
            micro = max(1, cfg.grad_accumulation)
            measure = sizer.enabled and step % 10 == 5 and len(batch) >= 8
            if measure:
                micro = max(micro, 4)
            size = math.ceil(len(batch) / micro)
            per_losses: list[torch.Tensor] = []
            micro_grads: list[torch.Tensor] = []
            total_loss = 0.0
            prev = None
            for m in range(micro):
                part = slice(m * size, (m + 1) * size)
                chunk, w = batch[part], weights[part]
                if not chunk:
                    continue
                loss, per, parts = self._loss(chunk, w)
                self.precision.backward(loss * len(chunk) / len(batch))
                per_losses.append(per)
                total_loss += float(loss.detach()) * len(chunk) / len(batch)
                ewc_sum += parts.get("ewc", 0.0) / micro
                lwf_sum += parts.get("lwf", 0.0) / micro
                report.tokens += int(parts["tokens"])
                if measure:
                    g = flat_grad(params).detach().clone()
                    micro_grads.append((g - prev if prev is not None else g) * len(batch) / len(chunk))
                    prev = g
            self.precision.step(opt, params, cfg.max_grad_norm)
            losses = torch.cat(per_losses).float().cpu().numpy().tolist()
            self.sampler.update([e.key for e in batch], losses)
            if self.replay is not None and old:
                self.replay.update_priorities(old, losses[len(new):])
                self.replay.anneal(step / max(1, steps))
            if measure:
                sizer.observe(micro_grads, size)
                sizer.propose(self.memory_ok())
            if sched.observe(total_loss):
                report.lr_reductions += 1
            if drift is not None and drift.update(total_loss):
                boost = max(boost, 10)
            report.loss_first = total_loss if report.loss_first is None else report.loss_first
            report.loss_last = total_loss
            if step % max(1, steps // 40) == 0 or step == steps - 1:
                report.curve.append((step, round(total_loss, 5)))
            report.steps += 1
            report.examples += len(new)
            report.replay_examples += len(old)
        self.adapter.eval()
        report.ewc_penalty = ewc_sum / max(1, report.steps)
        report.lwf_loss = lwf_sum / max(1, report.steps)
        report.sampler = self.sampler.stats()
        report.drift_events = drift.events if drift else 0
        if self.lwf is not None:
            self.lwf.end_task()
        if consolidate and report.steps:
            c0 = time.time()
            self.consolidate_task(task)
            report.overhead_seconds = time.time() - c0
        report.seconds = time.time() - started
        return report

    def consolidate_task(self, task: Task) -> dict[str, Any]:
        """After a task: admit its examples to the replay buffer and update the EWC anchor and Fisher."""
        out: dict[str, Any] = {}
        if self.replay is not None:
            out["replay_added"] = self.replay.add(list(task.train))
        if self.ewc is not None:
            out["ewc"] = self.ewc.consolidate(self.adapter, self.rng.sample(task.train, min(len(task.train),
                                                                                       self.ewc.samples)))
        return out

    def rehearse(self, examples: list[Example], steps: int, deadline: float | None = None,
                 should_stop: Callable[[], bool] | None = None, task_id: str = "relearning") -> TrainReport:
        """Targeted relearning: train on a given mixture (weak or forgotten material) with the protection
        strategies active but without registering a new task."""
        task = Task(task_id, "relearning", "mixed", None, None, train=examples)
        replay, self.replay = self.replay, None  # the mixture already contains the replayed material
        try:
            return self.train_task(task, steps=steps, deadline=deadline, should_stop=should_stop, consolidate=False)
        finally:
            self.replay = replay

"""Knowledge distillation and Learning without Forgetting.

``distillation_loss`` is the temperature-scaled KL divergence KL(p_T^teacher ‖ p_T^student)·T² over the positions
that carry loss (Hinton et al., 2015).

* **Learning without Forgetting** (Li & Hoiem, 2017): while training on a new task, the model's outputs on the
  new inputs are pulled towards those of the frozen model from before the task, preserving its behaviour without
  storing old data.
* **Model distillation**: a smaller student is trained to match a teacher on a transfer set, combining the
  distillation term with the ordinary next-token loss. Used to compress a consolidated model into a cheaper one
  and reported with the student/teacher size ratio and the loss gap on held-out examples.
"""

from __future__ import annotations

import time
from typing import Any

import torch
import torch.nn.functional as F

from ..common.logging import get_logger
from .tasks import Example

log = get_logger("learning.distillation")


def distillation_loss(student_logits: torch.Tensor, teacher_logits: torch.Tensor, mask: torch.Tensor,
                      temperature: float = 2.0) -> torch.Tensor:
    t = temperature
    vocab = min(student_logits.shape[-1], teacher_logits.shape[-1])
    s = F.log_softmax(student_logits[..., :vocab].float() / t, dim=-1)
    p = F.softmax(teacher_logits[..., :vocab].float() / t, dim=-1)
    kl = (p * (torch.log(p.clamp_min(1e-9)) - s)).sum(-1)  # [B, T]
    return (kl * mask).sum() / mask.sum().clamp_min(1.0) * t * t


class LwF:
    def __init__(self, temperature: float = 2.0, weight: float = 0.5) -> None:
        self.temperature = temperature
        self.weight = weight
        self.teacher: Any | None = None

    def start_task(self, adapter: Any) -> None:
        self.teacher = adapter.frozen_copy()

    def end_task(self) -> None:
        self.teacher = None

    def loss(self, batch: Any, student_logits: torch.Tensor) -> torch.Tensor:
        if self.teacher is None:
            return torch.zeros((), device=student_logits.device)
        with torch.no_grad():
            teacher_logits = self.teacher.logits(batch.input_ids)
        # all non-pad positions: preserve the old model's predictions on the new inputs
        mask = (batch.input_ids != getattr(self.teacher.tokenizer, "pad_id", -1)).float()
        return self.weight * distillation_loss(student_logits, teacher_logits, mask, self.temperature)


def distill_model(teacher: Any, student: Any, train: list[Example], holdout: list[Example], steps: int = 200,
                  batch_size: int = 16, lr: float = 3e-3, temperature: float = 2.0, weight: float = 0.7,
                  seed: int = 0) -> dict[str, Any]:
    """Train ``student`` to imitate ``teacher``. Returns sizes and held-out losses of both."""
    import random

    from ..optimisation.training_optimizer import LRController, make_optimizer

    rng = random.Random(seed)
    started = time.time()
    teacher.eval()
    student.train()
    params = student.trainable_parameters()
    opt = make_optimizer(params, lr, 0.01)
    sched = LRController(lr, steps, warmup_steps=max(1, steps // 10))
    for step in range(steps):
        sched.apply(opt, step)
        chunk = rng.sample(train, min(batch_size, len(train)))
        batch = student.encode([e.prompt for e in chunk], [e.completion for e in chunk])
        logits = student.logits(batch.input_ids)
        with torch.no_grad():
            t_logits = teacher.logits(batch.input_ids)
        hard = student.per_example_loss(batch, logits).mean()
        soft = distillation_loss(logits, t_logits, batch.loss_mask, temperature)
        loss = (1 - weight) * hard + weight * soft
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        opt.step()
    student.eval()

    def heldout_loss(model: Any) -> float:
        if not holdout:
            return float("nan")
        scores = model.score([e.prompt for e in holdout], [e.completion for e in holdout])
        return float(-scores.mean())

    t_loss, s_loss = heldout_loss(teacher), heldout_loss(student)
    return {"teacher_parameters": teacher.n_parameters(), "student_parameters": student.n_parameters(),
            "size_ratio": teacher.n_parameters() / max(1, student.n_parameters()), "teacher_holdout_loss": t_loss,
            "student_holdout_loss": s_loss, "loss_gap": s_loss - t_loss, "steps": steps,
            "seconds": time.time() - started}

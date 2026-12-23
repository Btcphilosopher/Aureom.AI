"""Training efficiency: learning-rate control, mixed precision, gradient accumulation, adaptive batch size and
dynamic sampling.

* ``LRController`` – linear warm-up, cosine decay, and plateau reduction: when the smoothed loss has not improved
  for ``patience`` evaluations the rate is multiplied by ``factor`` (adaptive learning rate).
* ``Precision`` – autocast + gradient scaling. ``auto`` picks bf16 on CUDA devices that support it, fp16 with a
  GradScaler on other CUDA devices and full precision on CPU (CPU bf16 can be requested explicitly).
* ``AdaptiveBatchSizer`` – estimates the gradient noise scale B_noise = tr(Σ)/|G|² from micro-batch gradients
  (McCandlish et al., 2018) and grows the batch towards it while memory allows; never beyond ``max_batch``.
* ``DynamicSampler`` – keeps an exponential moving average of each example's loss and skips examples the model
  already represents well (loss below ``well_represented``), re-checking a random ``spot_check`` fraction of them so
  that forgetting is still noticed. Skipped work is reported, so compute saved is measurable.
"""

from __future__ import annotations

import contextlib
import math
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import torch


@dataclass
class LRController:
    base_lr: float
    total_steps: int
    warmup_steps: int = 20
    min_ratio: float = 0.05
    patience: int = 3
    factor: float = 0.5
    smoothing: float = 0.9
    scale: float = 1.0
    best: float = math.inf
    bad: int = 0
    ema: float | None = None
    reductions: int = 0

    def lr(self, step: int) -> float:
        if step < self.warmup_steps:
            value = self.base_lr * (step + 1) / max(1, self.warmup_steps)
        else:
            progress = (step - self.warmup_steps) / max(1, self.total_steps - self.warmup_steps)
            cosine = 0.5 * (1 + math.cos(math.pi * min(1.0, progress)))
            value = self.base_lr * (self.min_ratio + (1 - self.min_ratio) * cosine)
        return value * self.scale

    def observe(self, loss: float) -> bool:
        """Feed a (validation or training) loss; returns True when the rate was reduced."""
        self.ema = loss if self.ema is None else self.smoothing * self.ema + (1 - self.smoothing) * loss
        if self.ema < self.best - 1e-4:
            self.best, self.bad = self.ema, 0
            return False
        self.bad += 1
        if self.bad >= self.patience:
            self.scale *= self.factor
            self.bad = 0
            self.reductions += 1
            return True
        return False

    def apply(self, optimizer: torch.optim.Optimizer, step: int) -> float:
        value = self.lr(step)
        for group in optimizer.param_groups:
            group["lr"] = value * group.get("lr_multiplier", 1.0)
        return value


class Precision:
    def __init__(self, mode: str, device: torch.device | str) -> None:
        device = torch.device(device)
        self.device_type = device.type
        self.dtype: torch.dtype | None = None
        if mode == "auto":
            if device.type == "cuda":
                self.dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        elif mode == "bf16":
            self.dtype = torch.bfloat16
        elif mode == "fp16" and device.type == "cuda":
            self.dtype = torch.float16
        self.scaler = torch.amp.GradScaler("cuda") if self.dtype == torch.float16 else None

    @property
    def name(self) -> str:
        return {torch.bfloat16: "bf16", torch.float16: "fp16"}.get(self.dtype, "fp32")

    def autocast(self) -> contextlib.AbstractContextManager:
        if self.dtype is None:
            return contextlib.nullcontext()
        return torch.autocast(device_type=self.device_type, dtype=self.dtype)

    def backward(self, loss: torch.Tensor) -> None:
        if self.scaler is not None:
            self.scaler.scale(loss).backward()
        else:
            loss.backward()

    def step(self, optimizer: torch.optim.Optimizer, params: list[torch.nn.Parameter], max_norm: float) -> float:
        if self.scaler is not None:
            self.scaler.unscale_(optimizer)
        norm = float(torch.nn.utils.clip_grad_norm_(params, max_norm)) if max_norm > 0 else 0.0
        if self.scaler is not None:
            self.scaler.step(optimizer)
            self.scaler.update()
        else:
            optimizer.step()
        return norm


@dataclass
class AdaptiveBatchSizer:
    batch: int
    max_batch: int
    min_batch: int = 4
    enabled: bool = True
    history: list[float] = field(default_factory=list)
    noise_scale: float | None = None

    def observe(self, micro_grads: list[torch.Tensor], micro_size: int) -> None:
        """Estimate B_noise from k micro-batch gradients g_i (each from ``micro_size`` examples):
        |G|² ≈ |mean g|² − tr(Σ)/(k·b) and tr(Σ) ≈ b·mean|g_i − mean g|²·k/(k−1)."""
        if not self.enabled or len(micro_grads) < 2:
            return
        g = torch.stack(micro_grads)
        mean = g.mean(dim=0)
        k = len(micro_grads)
        trace = micro_size * float(((g - mean) ** 2).sum(dim=1).mean()) * k / (k - 1)
        g2 = float((mean ** 2).sum()) - trace / (k * micro_size)
        if g2 <= 0:
            return
        estimate = trace / g2
        self.history.append(estimate)
        self.noise_scale = sum(self.history[-5:]) / len(self.history[-5:])

    def propose(self, memory_ok: bool = True) -> int:
        if not self.enabled or self.noise_scale is None:
            return self.batch
        if not memory_ok:
            self.batch = max(self.min_batch, self.batch // 2)
        elif self.noise_scale > 1.5 * self.batch and self.batch < self.max_batch:
            self.batch = min(self.max_batch, self.batch * 2)
        elif self.noise_scale < 0.5 * self.batch and self.batch > self.min_batch:
            self.batch = max(self.min_batch, self.batch // 2)
        return self.batch


class DynamicSampler:
    """Loss-aware example selection with skip accounting."""

    def __init__(self, well_represented: float, spot_check: float = 0.1, smoothing: float = 0.7,
                 enabled: bool = True, seed: int = 0) -> None:
        self.threshold = well_represented
        self.spot_check = spot_check
        self.smoothing = smoothing
        self.enabled = enabled
        self.loss: dict[str, float] = {}
        self.skipped = 0
        self.considered = 0
        self.rng = random.Random(seed)

    def update(self, keys: list[str], losses: list[float]) -> None:
        for key, value in zip(keys, losses):
            old = self.loss.get(key)
            self.loss[key] = value if old is None else self.smoothing * old + (1 - self.smoothing) * value

    def keep(self, key: str) -> bool:
        self.considered += 1
        if not self.enabled:
            return True
        value = self.loss.get(key)
        if value is None or value >= self.threshold or self.rng.random() < self.spot_check:
            return True
        self.skipped += 1
        return False

    def filter(self, items: list[Any], key=lambda x: x.key) -> list[Any]:  # noqa: ANN001
        return [x for x in items if self.keep(key(x))]

    def stats(self) -> dict[str, Any]:
        return {"considered": self.considered, "skipped": self.skipped,
                "skip_fraction": self.skipped / self.considered if self.considered else 0.0,
                "tracked": len(self.loss), "threshold": self.threshold}

    def state(self) -> dict[str, Any]:
        return {"loss": self.loss}

    def load(self, state: dict[str, Any]) -> None:
        self.loss = dict(state.get("loss", {}))


def make_optimizer(params: list[torch.nn.Parameter], lr: float, weight_decay: float) -> torch.optim.Optimizer:
    decay = [p for p in params if p.ndim >= 2]
    no_decay = [p for p in params if p.ndim < 2]
    groups = [{"params": decay, "weight_decay": weight_decay}, {"params": no_decay, "weight_decay": 0.0}]
    groups = [g for g in groups if g["params"]]
    kwargs: dict[str, Any] = {"lr": lr, "betas": (0.9, 0.98), "eps": 1e-8}
    if torch.cuda.is_available():
        kwargs["fused"] = True
    try:
        return torch.optim.AdamW(groups, **kwargs)
    except (TypeError, RuntimeError):
        kwargs.pop("fused", None)
        return torch.optim.AdamW(groups, **kwargs)


def flat_grad(params: list[torch.nn.Parameter]) -> torch.Tensor:
    return torch.cat([(p.grad if p.grad is not None else torch.zeros_like(p)).reshape(-1) for p in params])


def chunks(items: list[Any], size: int) -> Iterator[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]

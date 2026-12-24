"""Elastic Weight Consolidation (Kirkpatrick et al., 2017), online variant (Schwarz et al., 2018).

After a task is learned, the diagonal of the empirical Fisher information F is estimated from per-example
gradients of the log-likelihood on that task's training examples. Training on later tasks adds

    L_EWC = (λ / 2) · Σ_i F_i (θ_i − θ*_i)²

which anchors parameters that mattered for earlier tasks. The online variant keeps one running Fisher,
F ← γ·F_old + F_new, and one anchor θ* (the parameters after the most recent consolidation), so memory does not
grow with the number of tasks.

Parameters are named canonically (independent of LoRA wrapping). With LoRA the base weights are frozen at θ*,
so the penalty acts on the effective change ΔW = (α/r)·B·A, and the Fisher covers only the wrapped weights: the
consolidation therefore survives merging adapters into the base model, and stays cheap for large models.
"""

from __future__ import annotations

import io
from typing import Any

import torch

from ..infrastructure.object_store import ObjectStore
from .tasks import Example


def canonical(name: str) -> str:
    """Parameter name independent of LoRA wrapping ('blocks.0.attn.qkv.base.weight' -> 'blocks.0.attn.qkv.weight')."""
    return name.replace(".base.", ".")


def effective_parameters(adapter: Any) -> dict[str, torch.Tensor]:
    """Current value of every parameter that training can change, under its canonical name. For a LoRA-wrapped
    linear layer that is the effective weight W + (α/r)·B·A, so EWC constrains the change LoRA makes to W."""
    from ..infrastructure.model_adapter import LoRALinear

    out: dict[str, torch.Tensor] = {}
    lora_bases = set()
    for mname, module in adapter.module.named_modules():
        if isinstance(module, LoRALinear):
            delta = (module.lora_b @ module.lora_a) * module.scale
            weight = module.base.weight + (delta.T if module.transposed else delta)
            out[canonical(f"{mname}.base.weight")] = weight
            lora_bases.add(f"{mname}.base.weight")
    for n, p in adapter.module.named_parameters():
        if p.requires_grad and ".lora_" not in n and n not in lora_bases:
            out[canonical(n)] = p
    return out


class EWC:
    def __init__(self, lam: float = 40.0, gamma: float = 0.9, samples: int = 96) -> None:
        self.lam = lam
        self.gamma = gamma
        self.samples = samples
        self.fisher: dict[str, torch.Tensor] = {}
        self.anchor: dict[str, torch.Tensor] = {}
        self.consolidations = 0

    @property
    def active(self) -> bool:
        return bool(self.fisher)

    def estimate_fisher(self, adapter: Any, examples: list[Example], batch_size: int = 8) -> dict[str, torch.Tensor]:
        """Diagonal empirical Fisher of the parameters training can change (for a LoRA model: the wrapped base
        weights), from gradients of the log-likelihood over micro-batches of ``batch_size`` examples."""
        targets = set(effective_parameters(adapter))
        params = [(n, p) for n, p in adapter.module.named_parameters() if canonical(n) in targets]
        flags = {n: p.requires_grad for n, p in params}
        for _, p in params:
            p.requires_grad_(True)
        fisher = {canonical(n): torch.zeros_like(p) for n, p in params}
        subset = examples[: self.samples]
        was_training = adapter.module.training
        adapter.module.eval()
        count = 0
        try:
            for start in range(0, len(subset), batch_size):
                chunk = subset[start:start + batch_size]
                batch = adapter.encode([e.prompt for e in chunk], [e.completion for e in chunk])
                adapter.module.zero_grad(set_to_none=True)
                adapter.per_example_loss(batch).sum().backward()
                for n, p in params:
                    if p.grad is not None:
                        fisher[canonical(n)] += p.grad.detach() ** 2 / len(chunk)
                count += 1
        finally:
            adapter.module.zero_grad(set_to_none=True)
            for n, p in params:
                p.requires_grad_(flags[n])
            if was_training:
                adapter.module.train()
        return {n: f / max(1, count) for n, f in fisher.items()}

    def consolidate(self, adapter: Any, examples: list[Example]) -> dict[str, float]:
        if not examples:
            return {"fisher_total": 0.0, "parameters": 0, "consolidations": self.consolidations}
        new = self.estimate_fisher(adapter, examples)
        for n, f in new.items():
            if n in self.fisher and self.fisher[n].shape == f.shape:
                self.fisher[n] = self.gamma * self.fisher[n].to(f.device) + f
            else:
                self.fisher[n] = f
        with torch.no_grad():
            current = {n: v.detach().clone() for n, v in effective_parameters(adapter).items()}
        self.anchor.update(current)
        self.consolidations += 1
        total = sum(float(f.sum()) for f in self.fisher.values())
        return {"fisher_total": total, "parameters": sum(f.numel() for f in self.fisher.values()),
                "consolidations": self.consolidations}

    def penalty(self, adapter: Any) -> torch.Tensor:
        device = adapter.device
        if not self.fisher:
            return torch.zeros((), device=device)
        terms = []
        for n, value in effective_parameters(adapter).items():
            f, a = self.fisher.get(n), self.anchor.get(n)
            if f is None or a is None or f.shape != value.shape:
                continue
            terms.append((f.to(device) * (value - a.to(device)) ** 2).sum())
        if not terms:
            return torch.zeros((), device=device)
        return 0.5 * self.lam * torch.stack(terms).sum()

    def stats(self) -> dict[str, Any]:
        return {"active": self.active, "lambda": self.lam, "gamma": self.gamma,
                "consolidations": self.consolidations,
                "fisher_mean": (sum(float(f.sum()) for f in self.fisher.values())
                                / max(1, sum(f.numel() for f in self.fisher.values()))) if self.fisher else 0.0}

    # -- persistence
    def save(self, store: ObjectStore, key: str = "learning/ewc.pt") -> None:
        buffer = io.BytesIO()
        torch.save({"fisher": {k: v.cpu() for k, v in self.fisher.items()},
                    "anchor": {k: v.cpu() for k, v in self.anchor.items()},
                    "consolidations": self.consolidations}, buffer)
        store.put(key, buffer.getvalue())

    def load(self, store: ObjectStore, key: str = "learning/ewc.pt") -> bool:
        if not store.exists(key):
            return False
        state = torch.load(io.BytesIO(store.get(key)), map_location="cpu", weights_only=True)
        self.fisher, self.anchor = state["fisher"], state["anchor"]
        self.consolidations = int(state.get("consolidations", 0))
        return True

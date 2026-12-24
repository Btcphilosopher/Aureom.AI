"""Parameter-efficient continual fine-tuning (LoRA).

Each cycle's new knowledge is learned in fresh low-rank adapters on top of the frozen production weights; at
consolidation the adapters are merged into the base weights (W ← W + (α/r)·B·A) so the next cycle starts from a
single plain model. Only the adapters' parameters are trained, which bounds how far one cycle can move the model,
and makes training feasible for large models: a GENII platform model behind the remote adapter is fine-tuned by
the platform itself (``fine_tune`` operation with ``method="lora"``) from the same examples.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..common.logging import get_logger
from .tasks import Example

log = get_logger("learning.peft")


@dataclass
class PEFTReport:
    wrapped_layers: int
    trainable_parameters: int
    total_parameters: int

    @property
    def trainable_fraction(self) -> float:
        return self.trainable_parameters / max(1, self.total_parameters)

    def to_dict(self) -> dict[str, Any]:
        return {"wrapped_layers": self.wrapped_layers, "trainable_parameters": self.trainable_parameters,
                "total_parameters": self.total_parameters, "trainable_fraction": self.trainable_fraction}


class PEFT:
    def __init__(self, rank: int = 8, alpha: float = 16.0, targets: list[str] | None = None) -> None:
        self.rank = rank
        self.alpha = alpha
        self.targets = targets

    def prepare(self, adapter: Any) -> PEFTReport:
        wrapped = 0
        if not adapter.has_lora():
            wrapped = adapter.enable_lora(self.rank, self.alpha, self.targets)
            if wrapped == 0:
                raise ValueError("no layers matched the LoRA targets; set learning.model.hf_lora_targets")
        return PEFTReport(wrapped, adapter.n_trainable(), adapter.n_parameters())

    @staticmethod
    def merge(adapter: Any) -> int:
        if not adapter.has_lora():
            return 0
        merged = adapter.merge_lora()
        log.info("merged %d LoRA adapters into the base weights", merged)
        return merged

    @staticmethod
    def remote(adapter: Any, examples: list[Example], **params: Any) -> dict[str, Any]:
        """Delegate LoRA fine-tuning to a GENII platform model."""
        if "fine_tune" not in getattr(adapter, "capabilities", ()):
            raise TypeError(f"{type(adapter).__name__} cannot fine-tune remotely")
        payload = [{"prompt": e.prompt, "completion": e.completion, "weight": e.weight, "origin": e.origin}
                   for e in examples]
        return adapter.fine_tune(payload, method="lora", **params)

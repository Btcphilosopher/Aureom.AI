"""Distributed data-parallel training with torch.distributed.

Launch several workers with ``torchrun --nproc_per_node N -m genii_continual.main train ...``; each worker reads
RANK / WORLD_SIZE / MASTER_ADDR / MASTER_PORT from the environment. Gradients are averaged with all-reduce after
every backward pass (``average_gradients``), batches are sharded by rank (``shard``) and metrics are reduced
(``all_reduce_mean``), so the continual learner runs unchanged on one CPU or many GPUs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, TypeVar

import torch
import torch.distributed as dist

T = TypeVar("T")


@dataclass
class DistributedContext:
    rank: int = 0
    world_size: int = 1
    local_rank: int = 0
    backend: str = "none"

    @property
    def enabled(self) -> bool:
        return self.world_size > 1 and dist.is_available() and dist.is_initialized()

    @property
    def is_main(self) -> bool:
        return self.rank == 0

    def device(self) -> torch.device:
        if self.backend == "nccl" and torch.cuda.is_available():
            return torch.device("cuda", self.local_rank)
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def init_distributed(backend: str = "auto") -> DistributedContext:
    world = int(os.environ.get("WORLD_SIZE", "1"))
    rank = int(os.environ.get("RANK", "0"))
    local = int(os.environ.get("LOCAL_RANK", "0"))
    if world <= 1 or backend == "none" or not dist.is_available():
        return DistributedContext()
    if backend == "auto":
        backend = "nccl" if torch.cuda.is_available() else "gloo"
    if not dist.is_initialized():
        dist.init_process_group(backend=backend, rank=rank, world_size=world)
    if backend == "nccl":
        torch.cuda.set_device(local)
    return DistributedContext(rank=rank, world_size=world, local_rank=local, backend=backend)


def shard(items: list[T], ctx: DistributedContext) -> list[T]:
    """This worker's share of a list (round-robin, so every worker gets nearly the same amount)."""
    if ctx.world_size <= 1:
        return items
    return items[ctx.rank::ctx.world_size]


def average_gradients(parameters: list[torch.nn.Parameter], ctx: DistributedContext) -> None:
    if not ctx.enabled:
        return
    for p in parameters:
        if p.grad is None:
            p.grad = torch.zeros_like(p)
        dist.all_reduce(p.grad, op=dist.ReduceOp.SUM)
        p.grad /= ctx.world_size


def broadcast_parameters(parameters: list[torch.nn.Parameter], ctx: DistributedContext) -> None:
    """Start every worker from rank 0's weights."""
    if not ctx.enabled:
        return
    with torch.no_grad():
        for p in parameters:
            dist.broadcast(p.data, src=0)


def all_reduce_mean(value: float, ctx: DistributedContext) -> float:
    if not ctx.enabled:
        return value
    t = torch.tensor([value], dtype=torch.float64)
    dist.all_reduce(t, op=dist.ReduceOp.SUM)
    return float(t.item() / ctx.world_size)


def barrier(ctx: DistributedContext) -> None:
    if ctx.enabled:
        dist.barrier()


def shutdown(ctx: DistributedContext) -> None:
    if ctx.enabled:
        dist.destroy_process_group()


def describe(ctx: DistributedContext) -> dict[str, Any]:
    return {"rank": ctx.rank, "world_size": ctx.world_size, "backend": ctx.backend,
            "cuda_devices": torch.cuda.device_count()}

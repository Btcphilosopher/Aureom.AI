"""Runs subproblems as soon as what they need is there, and side by side where they do not depend on each other."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from .dependency_graph import DependencyGraph


class TaskAllocator:
    def __init__(self, parallel: int) -> None:
        self.parallel = parallel

    async def run(self, graph: DependencyGraph, work: Callable[[str], Awaitable[bool]], skipped: Callable[[str], None]) -> dict[str, bool]:
        """Call `work` for every node. A node that needs a failed one is not attempted; `skipped` is told instead."""
        results: dict[str, asyncio.Task[bool]] = {}
        slots = asyncio.Semaphore(self.parallel)

        async def attempt(node: str) -> bool:
            earlier = [await asyncio.shield(results[n]) for n in graph.needs(node)]
            if not all(earlier):
                skipped(node)
                return False
            async with slots:
                return await work(node)

        async with asyncio.TaskGroup() as group:
            for node in graph.order():
                results[node] = group.create_task(attempt(node))
        return {node: task.result() for node, task in results.items()}

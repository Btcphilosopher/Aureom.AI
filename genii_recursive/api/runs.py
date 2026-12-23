"""Keeps the runs of this process: queues them, carries them out, and hands out their state."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import OrderedDict
from dataclasses import dataclass

from ..core.recursive_controller import RecursiveEngine, Run, RunRecord
from ..infrastructure.events import Event
from ..memory.reasoning_memory import ReasoningMemory
from .schemas import RunRequest, RunSummary


@dataclass
class _Entry:
    run: Run
    request: RunRequest
    task: asyncio.Task[None] | None = None
    waiting: bool = True


class RunManager:
    def __init__(self, engine: RecursiveEngine) -> None:
        self.engine = engine
        self.entries: OrderedDict[str, _Entry] = OrderedDict()
        self._places = asyncio.Semaphore(engine.settings.api.max_concurrent_runs)

    @property
    def memory(self) -> ReasoningMemory | None:
        return self.engine.memory if isinstance(self.engine.memory, ReasoningMemory) else None

    def submit(self, request: RunRequest) -> RunSummary:
        from ..evaluation.benchmarks import profile_of
        from ..meta.strategy_selector import StrategySelector

        settings = self.engine.settings
        problem = request.problem()
        strategies = None
        if request.profile == "parallel":
            state = self.engine.representer.read(problem)
            names = StrategySelector(learned=False).choose(state, request.max_branches or settings.recursion.max_branches)
            strategies = [s.name for s in names]
        profile = profile_of(request.profile, settings.recursion.max_iterations, strategies)
        if request.max_iterations is not None and request.profile in ("recursive", "full"):
            profile.max_iterations = request.max_iterations
        if request.max_branches is not None and request.profile == "full":
            profile.max_branches = request.max_branches
        limits = {"max_tokens": request.max_tokens, "max_seconds": request.max_seconds}
        budget = settings.budget.model_copy(update={k: min(v, getattr(settings.budget, k)) for k, v in limits.items() if v is not None})
        run = self.engine.start(problem, profile=profile, budget=budget)
        entry = self.entries[run.id] = _Entry(run, request)
        entry.task = asyncio.create_task(self._carry_out(entry))
        self._forget_old()
        return self.summary(run.id)

    async def _carry_out(self, entry: _Entry) -> None:
        async with self._places:
            entry.waiting = False
            if entry.run.context.cancelled:
                entry.run.status = "cancelled"
                entry.run.log.close()
                return
            # The time spent waiting for a place does not count against the time limit.
            entry.run.context.started = time.monotonic()
            await self.engine.execute(entry.run)

    def _forget_old(self) -> None:
        ended = [k for k, e in self.entries.items() if e.task and e.task.done()]
        for key in ended[: max(0, len(self.entries) - self.engine.settings.api.keep_runs)]:
            del self.entries[key]

    def cancel(self, run_id: str) -> bool:
        entry = self.entries.get(run_id)
        if entry is None or (entry.task and entry.task.done()):
            return False
        entry.run.cancel()
        return True

    async def record(self, run_id: str) -> RunRecord | None:
        """From this process, else from memory."""
        if entry := self.entries.get(run_id):
            return entry.run.record()
        return await asyncio.to_thread(self.memory.run, run_id) if self.memory else None

    def events(self, run_id: str) -> list[Event]:
        entry = self.entries.get(run_id)
        return entry.run.log.events if entry else []

    def summary(self, run_id: str) -> RunSummary:
        entry = self.entries[run_id]
        run = entry.run
        root = run.work[run.tree.root_id]
        best = root.best
        verdict = root.manager.reports[best.id].verdict.value if best else None
        return RunSummary(
            id=run.id, status="queued" if entry.waiting else run.status, problem=run.problem.text, profile=run.profile.name,
            answer=best.answer if best else None, verdict=verdict, confidence=root.manager.quality[best.id].accuracy if best else None,
            cycles=max(0, len(root.monitor.cycles) - 1), tokens=run.context.usage.tokens,
            seconds=0 if entry.waiting else run.seconds if run.seconds is not None else run.context.seconds,
            started_at=run.started_at, stop=run.stop, live=True,
        )  # fmt: skip

    async def list(self, limit: int = 50) -> list[RunSummary]:
        found = [self.summary(key) for key in reversed(self.entries)]
        if self.memory and len(found) < limit:
            for row in await asyncio.to_thread(self.memory.runs, limit):
                if row.id not in self.entries:
                    found.append(
                        RunSummary(
                            id=row.id, status="finished", problem=row.problem, profile=row.profile, answer=row.answer, verdict=row.verdict,
                            confidence=row.confidence, cycles=row.cycles, tokens=row.tokens, seconds=row.seconds,
                            started_at=row.created_at.timestamp(), stop=row.stop,
                        )
                    )  # fmt: skip
        return found[:limit]

    @property
    def counts(self) -> tuple[int, int]:
        """Running and waiting."""
        open_ones = [e for e in self.entries.values() if e.task and not e.task.done()]
        return sum(not e.waiting for e in open_ones), sum(e.waiting for e in open_ones)

    async def close(self) -> None:
        tasks = [e.task for e in self.entries.values() if e.task and not e.task.done()]
        for entry in self.entries.values():
            entry.run.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(task, 5)
        await self.engine.close()

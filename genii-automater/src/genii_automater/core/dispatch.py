"""Hands runs to whatever carries them out: this process, or Celery workers."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..workflows.engine import Engine
from .runtime import Runtime

log = logging.getLogger("genii.dispatch")


class LocalDispatcher:
    """Runs executions as tasks in this process. Work survives a restart because it lives in the database."""

    def __init__(self, engine: Engine, *, limit: int = 8) -> None:
        self.engine = engine
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._again: set[str] = set()
        self._limit = asyncio.Semaphore(limit)
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self) -> None:
        self._loop = asyncio.get_running_loop()

    def dispatch(self, execution_id: str) -> None:
        """Safe to call from any thread once ``bind`` has run on the loop that carries out the work."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        try:
            same = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            same = False
        if same:
            self._start(execution_id)
        else:
            self._loop.call_soon_threadsafe(self._start, execution_id)

    def _start(self, execution_id: str) -> None:
        if execution_id in self._tasks:
            self._again.add(execution_id)  # look once more after the current pass: something changed
            return
        task = asyncio.create_task(self._run(execution_id))
        self._tasks[execution_id] = task
        task.add_done_callback(lambda _: self._done(execution_id))

    async def _run(self, execution_id: str) -> None:
        async with self._limit:
            try:
                await self.engine.run(execution_id)
            except Exception:  # the run's record keeps its last true state; recovery picks it up when the lease ends
                log.exception("run %s stopped unexpectedly", execution_id)

    def _done(self, execution_id: str) -> None:
        self._tasks.pop(execution_id, None)
        if execution_id in self._again:
            self._again.discard(execution_id)
            self._start(execution_id)

    @property
    def active(self) -> set[str]:
        return set(self._tasks)

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
            await asyncio.sleep(0)

    async def stop(self) -> None:
        for run in list(self.engine.active.values()):
            run.stop("lost")
        for t in list(self._tasks.values()):
            t.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)


class CeleryDispatcher:
    """Puts runs on a Redis-backed queue served by ``genii-automater worker``."""

    def __init__(self, runtime: Runtime) -> None:
        from ..worker import make_celery

        self.app = make_celery(runtime.settings)

    def dispatch(self, execution_id: str) -> None:
        self.app.send_task("genii.run", args=[execution_id])

"""Where the expensive work of a run is carried out: in this process, on a Ray cluster, or by workers of the broker.

There are four kinds of job, all with JSON in and out, so that a job can cross a process or a network:

    generate      a language model call
    run_code      a program in the sandbox
    call_code     functions of a program in the sandbox
    solve         a formal model in the solver
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import heapq
import itertools
import json
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

from ..core.config import SchedulerSettings, Settings
from ..verification.formal import FormalModel, FormalResult
from .inference_client import ModelUnavailable
from .killable import JobFailed, JobTimeout, run_killable
from .model_adapter import GenerationRequest, ModelRegistry
from .sandbox import Sandbox

SOLVE_SECONDS = 10.0
MODEL_JOBS = {"generate"}


class Services:
    """What a process needs in order to carry out jobs."""

    def __init__(self, models: ModelRegistry, sandbox: Sandbox) -> None:
        self.models = models
        self.sandbox = sandbox

    @classmethod
    def from_settings(cls, settings: Settings) -> Services:
        return cls(ModelRegistry.from_settings(settings.models), Sandbox(settings.sandbox))

    async def close(self) -> None:
        await self.models.close()


async def _generate(services: Services, payload: dict[str, Any]) -> dict[str, Any]:
    request = GenerationRequest.model_validate(payload["request"])
    return (await services.models.get(payload["role"]).generate(request)).model_dump()


async def _run_code(services: Services, payload: dict[str, Any]) -> dict[str, Any]:
    return (await services.sandbox.run(payload["code"], payload.get("stdin", ""), payload.get("files"))).model_dump()


async def _call_code(services: Services, payload: dict[str, Any]) -> dict[str, Any]:
    return (await services.sandbox.call(payload["code"], payload["calls"], payload.get("shared", False))).model_dump()


async def _solve(services: Services, payload: dict[str, Any]) -> dict[str, Any]:
    model = FormalModel.model_validate(payload["model"])
    try:
        result = await run_killable("genii_recursive.verification.formal:solve", model, SOLVE_SECONDS)
    except (JobTimeout, JobFailed) as error:
        result = FormalResult(status="unsupported", detail=str(error))
    return result.model_dump()


JOBS: dict[str, Callable[[Services, dict[str, Any]], Awaitable[dict[str, Any]]]] = {
    "generate": _generate, "run_code": _run_code, "call_code": _call_code, "solve": _solve,
}  # fmt: skip


async def run_job(services: Services, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await JOBS[kind](services, payload)


class TaskScheduler(Protocol):
    name: str

    async def submit(self, kind: str, payload: dict[str, Any], priority: int = 0) -> dict[str, Any]:
        """Carry out a job and return its result. Cancelling the caller cancels the job."""

    async def close(self) -> None: ...


class _Slots:
    """A semaphore that wakes the most urgent waiter first, and the longest waiting among equals."""

    def __init__(self, count: int) -> None:
        self.free = count
        self.waiting: list[tuple[int, int, asyncio.Future[None]]] = []
        self._order = itertools.count()

    @contextlib.asynccontextmanager
    async def hold(self, priority: int) -> AsyncIterator[None]:
        if self.free > 0 and not self.waiting:
            self.free -= 1
        else:
            turn: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            heapq.heappush(self.waiting, (-priority, next(self._order), turn))
            try:
                await turn
            except asyncio.CancelledError:
                if turn.done() and not turn.cancelled():
                    self._release()
                raise
        try:
            yield
        finally:
            self._release()

    def _release(self) -> None:
        while self.waiting:
            *_, turn = heapq.heappop(self.waiting)
            if not turn.done():
                turn.set_result(None)
                return
        self.free += 1


class LocalScheduler:
    """Jobs in this process. Model calls and processor-bound jobs have separate limits."""

    name = "asyncio"

    def __init__(self, services: Services, settings: SchedulerSettings) -> None:
        self.services = services
        self._slots = {"model": _Slots(settings.model_concurrency), "cpu": _Slots(settings.cpu_concurrency)}

    async def submit(self, kind: str, payload: dict[str, Any], priority: int = 0) -> dict[str, Any]:
        async with self._slots["model" if kind in MODEL_JOBS else "cpu"].hold(priority):
            return await run_job(self.services, kind, payload)

    async def close(self) -> None:
        await self.services.close()


def _ray_job(kind: str, payload: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        services = Services.from_settings(Settings.model_validate(settings))
        try:
            return await run_job(services, kind, payload)
        finally:
            await services.close()

    return asyncio.run(run())


class RayScheduler:
    """Jobs as Ray tasks. Set RAY_ADDRESS to use a cluster; the package must be installed on its machines."""

    name = "ray"

    def __init__(self, settings: Settings) -> None:
        import ray

        self._ray = ray
        self._own = not ray.is_initialized()
        if self._own:
            # Workers must find this package, also when it runs from its source folder.
            path = os.pathsep.join(filter(None, [str(Path(__file__).parents[2]), os.environ.get("PYTHONPATH")]))
            ray.init(
                log_to_driver=False, include_dashboard=False, configure_logging=False,
                runtime_env={"env_vars": {"PYTHONPATH": path}},
            )  # fmt: skip
        self._settings = settings.model_dump()
        # A model call mostly waits, so it reserves a fraction of a processor.
        share = 1 / settings.scheduler.model_concurrency
        remote = ray.remote(_ray_job)
        self._tasks = {"model": remote.options(num_cpus=min(1, share)), "cpu": remote.options(num_cpus=1)}

    async def submit(self, kind: str, payload: dict[str, Any], priority: int = 0) -> dict[str, Any]:
        reference = self._tasks["model" if kind in MODEL_JOBS else "cpu"].remote(kind, payload, self._settings)
        try:
            return await asyncio.wrap_future(reference.future())
        except asyncio.CancelledError:
            self._ray.cancel(reference, force=False)
            raise
        except self._ray.exceptions.RayTaskError as error:
            raise ModelUnavailable(str(error.cause)) if kind in MODEL_JOBS else JobFailed(str(error.cause)) from error

    async def close(self) -> None:
        if self._own:
            self._ray.shutdown()


class BrokerConnection:
    """One JSON object per line, both ways, to the broker in `rust/`."""

    MAX_LINE = 32 * 2**20

    def __init__(self, address: str, token: str) -> None:
        host, _, port = address.rpartition(":")
        self.host, self.port, self.token = host, int(port), token
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def open(self) -> None:
        try:
            self.reader, self.writer = await asyncio.open_connection(self.host, self.port, limit=self.MAX_LINE)
        except OSError as error:
            raise ConnectionError(f"There is no broker at {self.host}:{self.port}. Start genii-broker first") from error
        await self.send({"op": "hello", "token": self.token})
        answer = await self.receive()
        if not answer or answer.get("op") != "welcome":
            raise ConnectionError(f"The broker refused the connection: {(answer or {}).get('error', 'closed')}")

    async def send(self, message: dict[str, Any]) -> None:
        assert self.writer is not None
        self.writer.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        await self.writer.drain()

    async def receive(self) -> dict[str, Any] | None:
        assert self.reader is not None
        line = await self.reader.readline()
        return json.loads(line) if line else None

    async def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
            with contextlib.suppress(OSError):
                await self.writer.wait_closed()


class BrokerScheduler:
    """Jobs handed to the broker, which gives them to whichever worker has room."""

    name = "broker"

    def __init__(self, settings: SchedulerSettings) -> None:
        self._connection = BrokerConnection(settings.broker_address, os.environ.get(settings.broker_token_env, ""))
        self._waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._stats: list[asyncio.Future[dict[str, Any]]] = []
        self._listener: asyncio.Task[None] | None = None
        self._opening = asyncio.Lock()

    async def _open(self) -> None:
        async with self._opening:
            if self._listener is None or self._listener.done():
                await self._connection.open()
                self._listener = asyncio.create_task(self._listen())

    async def _listen(self) -> None:
        reason = "The connection to the broker was lost"
        try:
            while message := await self._connection.receive():
                if message["op"] == "result":
                    future = self._waiting.pop(message["task_id"], None)
                    if future and not future.done():
                        future.set_result(message)
                elif message["op"] == "stats" and self._stats:
                    self._stats.pop(0).set_result(message)
                elif message["op"] == "error":
                    reason = f"The broker did not understand a message: {message['error']}"
                    break
        finally:
            for future in [*self._waiting.values(), *self._stats]:
                if not future.done():
                    future.set_exception(ConnectionError(reason))
            self._waiting.clear()
            self._stats.clear()

    async def submit(
        self, kind: str, payload: dict[str, Any], priority: int = 0, task_id: str | None = None,
        after: list[str] | None = None, timeout: float = 600,
    ) -> dict[str, Any]:  # fmt: skip
        """`after` names tasks that must succeed first."""
        await self._open()
        task_id = task_id or uuid.uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[task_id] = future
        task = {"task_id": task_id, "kind": kind, "payload": payload, "priority": priority, "after": after or [],
                "timeout_ms": int(timeout * 1000)}  # fmt: skip
        await self._connection.send({"op": "submit", "task": task})
        try:
            message = await future
        except asyncio.CancelledError:
            self._waiting.pop(task_id, None)
            with contextlib.suppress(OSError):
                await self._connection.send({"op": "cancel", "task_id": task_id})
            raise
        if message["state"] == "done":
            return message["result"]
        reason = f"{kind} {message['state']}: {message.get('error') or 'no reason given'}"
        raise ModelUnavailable(reason) if kind in MODEL_JOBS else JobFailed(reason)

    async def stats(self) -> dict[str, Any]:
        await self._open()
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._stats.append(future)
        await self._connection.send({"op": "stats"})
        return await future

    async def close(self) -> None:
        if self._listener:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener
        await self._connection.close()


async def work(settings: Settings, services: Services | None = None, ready: asyncio.Event | None = None) -> None:
    """Carry out jobs of the broker until the connection ends."""
    services = services or Services.from_settings(settings)
    scheduler = settings.scheduler
    connection = BrokerConnection(scheduler.broker_address, os.environ.get(scheduler.broker_token_env, ""))
    await connection.open()
    room = {k: scheduler.model_concurrency if k in MODEL_JOBS else scheduler.cpu_concurrency for k in JOBS}
    await connection.send({"op": "work", "room": room})
    if ready:
        ready.set()
    running: dict[str, asyncio.Task[None]] = {}

    async def carry_out(lease: dict[str, Any]) -> None:
        answer: dict[str, Any] = {"task_id": lease["task_id"], "attempt": lease["attempt"]}
        try:
            result = await run_job(services, lease["kind"], lease["payload"])
            answer |= {"op": "complete", "result": result}
        except Exception as error:
            retry = isinstance(error, ModelUnavailable)
            answer |= {"op": "fail", "error": f"{type(error).__name__}: {error}"[:500], "retry": retry}
        await connection.send(answer)

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(5)
            await connection.send({"op": "heartbeat"})

    def forget(task_id: str, _: asyncio.Task[None]) -> None:
        running.pop(task_id, None)

    beat = asyncio.create_task(heartbeat())
    try:
        while message := await connection.receive():
            task_id = message.get("task_id", "")
            if message["op"] == "lease":
                running[task_id] = task = asyncio.create_task(carry_out(message))
                task.add_done_callback(functools.partial(forget, task_id))
            elif message["op"] == "revoke" and task_id in running:
                running[task_id].cancel()
    finally:
        beat.cancel()
        for task in running.values():
            task.cancel()
        await connection.close()
        await services.close()


def build_scheduler(settings: Settings, services: Services | None = None) -> TaskScheduler:
    if settings.scheduler.backend == "ray":
        return RayScheduler(settings)
    if settings.scheduler.backend == "broker":
        return BrokerScheduler(settings.scheduler)
    return LocalScheduler(services or Services.from_settings(settings), settings.scheduler)

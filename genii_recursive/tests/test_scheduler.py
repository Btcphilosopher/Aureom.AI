"""The three ways of distributing work give the same results as doing it here."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import socket
import subprocess
from pathlib import Path

import pytest

from genii_recursive.core.config import Settings
from genii_recursive.core.recursive_controller import RecursiveEngine
from genii_recursive.infrastructure.model_adapter import ModelRegistry, ModelUnavailable, ScriptedAdapter
from genii_recursive.infrastructure.sandbox import Sandbox
from genii_recursive.infrastructure.task_scheduler import (
    BrokerConnection,
    BrokerScheduler,
    JobFailed,
    LocalScheduler,
    RayScheduler,
    Services,
    work,
)
from genii_recursive.tests.conftest import Script
from genii_recursive.tests.test_recursion import RECURSIVE, RIGHT, TICKETS, WRONG, other

BROKER = next((p for k in ("release", "debug") if (p := Path(__file__).parents[1] / "rust/target" / k / "genii-broker").exists()), None)
SOLVE = {"model": {"symbols": [{"name": "x"}], "statements": ["2*x + 1 == 10"], "target": "x"}}


def services(generator=None, verifier=None) -> Services:
    adapters = {"generator": ScriptedAdapter(generator or Script(), "small")}
    if verifier:
        adapters["critic"] = adapters["verifier"] = ScriptedAdapter(verifier, "other")
    return Services(ModelRegistry(adapters), Sandbox())


async def test_urgent_work_goes_first_and_the_limit_holds():
    active, most, order = 0, 0, []

    class Counting:
        identity = "counting"

        async def generate(self, request):
            nonlocal active, most
            active += 1
            most = max(most, active)
            await asyncio.sleep(0.01)
            active -= 1
            order.append(request.messages[1].content)
            return ScriptedAdapter(lambda r: "ok") and (await ScriptedAdapter(lambda r: "ok").generate(request))

        async def close(self): ...

    from genii_recursive.infrastructure.model_adapter import GenerationRequest

    scheduler = LocalScheduler(
        Services(ModelRegistry({"generator": Counting()}), Sandbox()),
        Settings.model_validate({"scheduler": {"model_concurrency": 2}}).scheduler,
    )

    def job(name: str, priority: int):
        request = GenerationRequest.ask("s", name).model_dump()
        return scheduler.submit("generate", {"role": "generator", "request": request}, priority)

    await asyncio.gather(job("first", 0), job("second", 0), job("slow", 0), job("slower", 0), job("urgent", 5))
    assert most == 2
    assert order[2] == "urgent"


@pytest.fixture
def broker(monkeypatch):
    """The real broker, on a free port."""
    if BROKER is None:
        pytest.skip("the broker is not built: cargo build --release in rust/")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{probe.getsockname()[1]}"
    monkeypatch.setenv("GENII_BROKER_TOKEN", "only-for-this-test")
    process = subprocess.Popen(
        [BROKER, "--listen", address], stdout=subprocess.PIPE, env=os.environ | {"GENII_BROKER_TOKEN": "only-for-this-test"}
    )
    assert process.stdout.readline()
    yield Settings.model_validate({"scheduler": {"backend": "broker", "broker_address": address}})
    process.terminate()
    process.wait()


async def start_worker(settings: Settings, given: Services) -> asyncio.Task:
    ready = asyncio.Event()
    task = asyncio.create_task(work(settings, given, ready))
    await asyncio.wait_for(ready.wait(), 5)
    return task


async def test_a_whole_run_through_the_broker(broker, settings):
    """Two workers, one engine, and the same result as in one process."""
    settings.scheduler = broker.scheduler
    generator, verifier = Script(direct=WRONG, improvement=RIGHT), other()
    workers = [await start_worker(broker, services(generator, verifier)) for _ in range(2)]
    engine = RecursiveEngine(settings, services=services(generator, verifier), scheduler=BrokerScheduler(broker.scheduler))
    record = await engine.solve(TICKETS, profile=RECURSIVE)
    assert record.synthesis.answer == "100"
    assert [c.answer for c in record.root.cycles] == ["120", "100"]
    stats = await engine.scheduler.stats()
    assert stats["finished"] >= record.usage.model_calls
    await engine.close()
    for worker in workers:
        worker.cancel()


async def test_work_of_a_lost_worker_is_done_by_another(broker):
    class Hanging:
        identity = "hanging"
        started = asyncio.Event()

        async def generate(self, request):
            self.started.set()
            await asyncio.sleep(60)

        async def close(self): ...

    first = await start_worker(broker, Services(ModelRegistry({"generator": Hanging()}), Sandbox()))
    scheduler = BrokerScheduler(broker.scheduler)
    from genii_recursive.infrastructure.model_adapter import GenerationRequest

    payload = {"role": "generator", "request": GenerationRequest.ask("s", "u").model_dump()}
    job = asyncio.create_task(scheduler.submit("generate", payload))
    await asyncio.wait_for(Hanging.started.wait(), 5)
    second = await start_worker(broker, services(lambda request: "from the second"))
    first.cancel()
    assert (await asyncio.wait_for(job, 10))["text"] == "from the second"
    second.cancel()
    await scheduler.close()


async def test_a_failed_job_says_why(broker):
    worker = await start_worker(broker, services())
    scheduler = BrokerScheduler(broker.scheduler)
    with pytest.raises((JobFailed, ModelUnavailable), match="solve"):
        await asyncio.wait_for(scheduler.submit("solve", {"model": "nonsense"}), 10)
    worker.cancel()
    await scheduler.close()


async def test_the_broker_wants_the_token(broker):
    connection = BrokerConnection(broker.scheduler.broker_address, "wrong")
    with pytest.raises(ConnectionError, match="refused"):
        await connection.open()


@pytest.mark.skipif(importlib.util.find_spec("ray") is None, reason="ray is not installed")
async def test_jobs_through_ray(settings, sandbox_available):
    scheduler = RayScheduler(settings)
    try:
        results = await asyncio.gather(*(scheduler.submit("solve", SOLVE) for _ in range(3)))
        assert all(r["values"] == ["4.5"] for r in results)
        if sandbox_available:
            assert (await scheduler.submit("run_code", {"code": "print(6 * 7)", "files": None}))["stdout"].strip() == "42"
        with pytest.raises(JobFailed):
            await scheduler.submit("solve", {"model": "nonsense"})
    finally:
        await scheduler.close()

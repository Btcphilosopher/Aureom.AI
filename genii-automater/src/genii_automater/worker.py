"""Celery worker. The queue only says that a run is ready; the database decides whether and how it runs."""

from __future__ import annotations

import asyncio
from typing import Any

from celery import Celery
from celery.signals import worker_process_shutdown

from .config import Settings, get_settings
from .core.runtime import Runtime
from .workflows.engine import Engine


def make_celery(settings: Settings) -> Celery:
    app = Celery("genii", broker=settings.redis_url)
    app.conf.update(
        task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1, task_ignore_result=True, task_serializer="json",
        accept_content=["json"], broker_connection_retry_on_startup=True, task_default_queue="genii",
    )  # fmt: skip
    return app


_state: dict[str, Any] = {}


def _runtime() -> tuple[asyncio.AbstractEventLoop, Engine]:
    """One event loop, database pool and browser per worker process, created after the fork."""
    if not _state:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def build() -> Runtime:
            return Runtime()

        _state.update(loop=loop, engine=Engine(loop.run_until_complete(build())))
    return _state["loop"], _state["engine"]


def register(app: Celery) -> Celery:
    @app.task(name="genii.run")
    def run(execution_id: str) -> None:
        loop, engine = _runtime()
        loop.run_until_complete(engine.run(execution_id))

    return app


@worker_process_shutdown.connect
def _close(**_: Any) -> None:
    if _state:
        _state["loop"].run_until_complete(_state["engine"].rt.close())
        _state.clear()


def main(concurrency: int = 2) -> None:
    app = register(make_celery(get_settings()))
    app.worker_main(
        ["worker", "--loglevel=INFO", f"--concurrency={concurrency}", "--without-mingle", "--without-gossip"]
    )

"""A worker process: take a job, do it, take the next."""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from contextlib import suppress

from genii_energy.config import Settings
from genii_energy.db.base import Database
from genii_energy.db.repository import prune_changes
from genii_energy.jobs import queue
from genii_energy.jobs.runner import Runner
from genii_energy.studies.core import load_engines

log = logging.getLogger("genii_energy.worker")


def work(settings: Settings, stop: threading.Event | None = None, once: bool = False) -> None:
    """Run until `stop` is set. With `once`, return when the queue is empty."""
    stop = stop or threading.Event()
    db, name = Database(settings.database), f"{socket.gethostname()}:{os.getpid()}"
    load_engines()
    runner = Runner(db, settings)
    pause = _pause(settings, stop)
    pruned = 0.0
    log.info("Worker %s is ready", name)
    while not stop.is_set():
        job = queue.claim(db, name, settings.lease_seconds)
        if job is None:
            if once:
                return
            if time.monotonic() - pruned > 3600:
                pruned = time.monotonic()
                with db.session() as s:
                    prune_changes(s)
            pause()
            continue
        if not job[0]:
            runner.give_up(*job[1:])
            continue
        ended = threading.Event()
        beat = threading.Thread(target=_beat, args=(db, job[0], name, settings.lease_seconds, ended), daemon=True)
        beat.start()
        try:
            runner.do(*job, worker=name)
        finally:
            ended.set()
            beat.join(5)


def _beat(db: Database, job_id: str, worker: str, lease: int, ended: threading.Event) -> None:
    """Keep the lease while the job runs, however long it takes."""
    while not ended.wait(max(1.0, lease / 3)):
        with suppress(Exception):
            queue.renew(db, job_id, worker, lease)


def _pause(settings: Settings, stop: threading.Event):  # type: ignore[no-untyped-def]
    if not settings.redis_url:
        return lambda: stop.wait(0.3)
    import redis

    client = redis.from_url(settings.redis_url, socket_timeout=5)

    def pause() -> None:
        try:
            client.brpop(["genii-energy:wake"], timeout=2)
        except redis.RedisError:
            stop.wait(1.0)

    return pause

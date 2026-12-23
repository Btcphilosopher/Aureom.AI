"""Run a function in a process of its own that is killed when its time or memory is used up.

Symbolic solving cannot be interrupted from a thread, so this is the only way a timeout can hold.
"""

from __future__ import annotations

import asyncio
import importlib
import multiprocessing
import resource
import threading
from multiprocessing.connection import Connection
from typing import Any

_context: Any = None
_lock = threading.Lock()


class JobTimeout(TimeoutError):
    pass


class JobFailed(RuntimeError):
    pass


def _processes() -> Any:
    global _context
    with _lock:
        if _context is None:
            _context = multiprocessing.get_context("forkserver")
            _context.set_forkserver_preload(["genii_recursive.verification.formal"])
        return _context


def _child(connection: Connection, target: str, argument: Any, seconds: float, memory_mb: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (int(seconds) + 1, int(seconds) + 2))
    resource.setrlimit(resource.RLIMIT_AS, (memory_mb * 2**20, memory_mb * 2**20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    module, _, name = target.partition(":")
    try:
        connection.send(("ok", getattr(importlib.import_module(module), name)(argument)))
    except MemoryError:
        connection.send(("error", "out of memory"))
    except BaseException as error:
        connection.send(("error", f"{type(error).__name__}: {str(error)[:300]}"))
    finally:
        connection.close()


def _run(target: str, argument: Any, seconds: float, memory_mb: int, stop: threading.Event) -> Any:
    context = _processes()
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(sender, target, argument, seconds, memory_mb), daemon=True)
    process.start()
    sender.close()
    try:
        waited = 0.0
        while not receiver.poll(0.05):
            waited += 0.05
            if waited >= seconds:
                raise JobTimeout(f"stopped after {seconds:g} s")
            if stop.is_set():
                raise JobFailed("cancelled")
        try:
            status, value = receiver.recv()
        except EOFError as error:
            raise JobFailed("the process ended without a result; it may have run out of memory") from error
        if status == "error":
            raise JobFailed(value)
        return value
    finally:
        if process.is_alive():
            process.kill()
        process.join()
        receiver.close()


async def run_killable(target: str, argument: Any, seconds: float = 10, memory_mb: int = 2048) -> Any:
    """Call `module:function` with one picklable argument. Raises JobTimeout or JobFailed."""
    stop = threading.Event()
    try:
        return await asyncio.to_thread(_run, target, argument, seconds, memory_mb, stop)
    finally:
        stop.set()

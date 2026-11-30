"""Application-side engine client.

* :class:`WorkerProcess` supervises one worker OS process (pipes, reader
  threads, exit detection, graceful and forced termination).
* :class:`EngineClient` tracks requests through their lifecycle
  ``submitted → acknowledged → completed | failed | cancelled | stale | lost``,
  rejects stale results, and restarts a crashed worker (bounded budget).

Stale results: every request records the project id and scene revision it was
computed from. When the result arrives the client asks the owner (via the
``revision_provider`` and/or a per-request ``stale_check``) whether that state
is still current; if not, the result is *rejected* — its handle ends in state
``stale`` and it is never delivered as a success.

Qt-free; callbacks run on reader threads (the Qt layer marshals them).
"""
from __future__ import annotations

import collections
import itertools
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.ids import new_id
from . import protocol as P
from .config import EngineConfig

SUBMITTED, ACKNOWLEDGED, COMPLETED, FAILED, CANCELLED, STALE, LOST = (
    "submitted", "acknowledged", "completed", "failed", "cancelled", "stale", "lost")
TERMINAL = (COMPLETED, FAILED, CANCELLED, STALE, LOST)


class EngineError(Exception):
    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details

    def __str__(self):
        return f"[{self.code}] {self.message}"


class StaleResultError(EngineError):
    pass


@dataclass
class RequestHandle:
    request: P.Request
    staleness: Any = "scene"
    on_done: Callable | None = None
    on_progress: Callable | None = None
    state: str = SUBMITTED
    result: Any = None
    error: dict | None = None
    progress: float = 0.0
    message: str = ""
    submitted_at: float = field(default_factory=time.time)
    acknowledged_at: float | None = None
    finished_at: float | None = None
    worker_pid: int | None = None
    _worker: Any = None
    _event: threading.Event = field(default_factory=threading.Event)

    @property
    def request_id(self):
        return self.request.request_id

    @property
    def done(self) -> bool:
        return self.state in TERMINAL

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)


class WorkerProcess:
    def __init__(self, cmd: list[str], env: dict, on_message, on_log, on_exit, cwd: str | None = None):
        self.cmd, self.env, self.cwd = cmd, env, cwd
        self.on_message, self.on_log, self.on_exit = on_message, on_log, on_exit
        self.proc: subprocess.Popen | None = None
        self._wlock = threading.Lock()
        self.stopping = False
        self.stderr_tail = collections.deque(maxlen=200)

    def start(self):
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env=self.env, cwd=self.cwd, bufsize=0, **kwargs)
        threading.Thread(target=self._read_stdout, name=f"aureom-out-{self.proc.pid}", daemon=True).start()
        threading.Thread(target=self._read_stderr, name=f"aureom-err-{self.proc.pid}", daemon=True).start()
        threading.Thread(target=self._wait, name=f"aureom-wait-{self.proc.pid}", daemon=True).start()

    @property
    def pid(self):
        return self.proc.pid if self.proc else None

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def send(self, msg: dict) -> bool:
        if not self.alive:
            return False
        try:
            with self._wlock:
                self.proc.stdin.write(P.encode(msg, marker=False))
                self.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _read_stdout(self):
        assert self.proc and self.proc.stdout
        for raw in iter(self.proc.stdout.readline, b""):
            try:
                msg = P.decode_worker_line(raw)
            except P.ProtocolError as e:
                self.on_log("error", f"protocol error: {e}")
                continue
            if msg is None:
                self.on_log("engine", raw.decode("utf-8", "replace").rstrip())
            else:
                self.on_message(msg)

    def _read_stderr(self):
        assert self.proc and self.proc.stderr
        for raw in iter(self.proc.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            self.stderr_tail.append(line)
            self.on_log("engine", line)

    def _wait(self):
        code = self.proc.wait()
        time.sleep(0.05)   # let readers drain the final lines
        self.on_exit(code, self.stopping)

    def stop(self, grace: float = 5.0):
        """Ask the worker to shut down; terminate, then kill, if it does not."""
        if self.proc is None:
            return
        self.stopping = True
        if self.alive:
            self.send({"protocol": P.PROTOCOL, "kind": P.SHUTDOWN})
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(grace)
            except subprocess.TimeoutExpired:
                self.kill()

    def kill(self):
        if self.proc is None or self.proc.poll() is not None:
            return
        self.stopping = True
        try:
            self.proc.terminate()
            self.proc.wait(2.0)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5.0)
        except OSError:
            pass


class EngineClient:
    def __init__(self, config: EngineConfig, role: str = "worker", auto_restart: bool = True, max_restarts: int = 3,
                 restart_window_s: float = 60.0, revision_provider: Callable[[str], int | None] | None = None,
                 log_sink: Callable[[str, str], None] | None = None,
                 status_sink: Callable[[str, dict], None] | None = None, allow_debug: bool = False,
                 cwd: str | None = None, command: list[str] | None = None):
        self.config = config
        self.role = role
        self.auto_restart = auto_restart
        self.max_restarts = max_restarts
        self.restart_window_s = restart_window_s
        self.revision_provider = revision_provider
        self.log_sink = log_sink or (lambda level, line: None)
        self.status_sink = status_sink or (lambda status, info: None)
        self.allow_debug = allow_debug
        self.cwd = cwd
        self._command = command
        self.worker: WorkerProcess | None = None
        self.pending: dict[str, RequestHandle] = {}
        self.history: collections.deque = collections.deque(maxlen=500)
        self._lock = threading.RLock()
        self._ready = threading.Event()
        self.ready_info: dict | None = None
        self.restart_times: collections.deque = collections.deque()
        self.restarts = 0
        self.stale_rejections = 0
        self.stopped = False
        self.last_exit: dict | None = None

    # ------------------------------------------------------------ lifecycle
    def command(self) -> list[str]:
        return list(self._command) if self._command else self.config.command(self.role, self.allow_debug)

    def start(self, wait_ready: bool = True, timeout: float = 180.0) -> None:
        with self._lock:
            self.stopped = False
            if self.worker is not None and self.worker.alive:
                return
            self._ready.clear()
            holder: dict = {}
            w = WorkerProcess(self.command(), self.config.environment() if self.config else dict(os.environ),
                              self._on_message, self._on_log,
                              lambda code, intentional: self._on_exit(holder["w"], code, intentional), self.cwd)
            holder["w"] = w
            self.worker = w
            w.start()
            self.status_sink("starting", {"pid": self.worker.pid, "role": self.role})
        if wait_ready and not self._ready.wait(timeout):
            raise EngineError(P.E_TIMEOUT, f"engine worker did not become ready within {timeout:.0f}s")

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            w = self.worker
        if w is not None:
            w.stop()
        self._fail_all(P.E_WORKER_EXITED, "engine stopped")

    @property
    def alive(self) -> bool:
        return self.worker is not None and self.worker.alive

    @property
    def pid(self):
        return self.worker.pid if self.worker else None

    def wait_ready(self, timeout: float = 180.0) -> bool:
        return self._ready.wait(timeout)

    def _on_exit(self, w: WorkerProcess, code: int, intentional: bool):
        tail = list(w.stderr_tail)[-30:]
        self.last_exit = {"code": code, "intentional": intentional, "stderr_tail": tail, "time": time.time()}
        current = w is self.worker
        if current:
            self._ready.clear()
        if intentional or self.stopped or not current:
            if current:
                self.status_sink("stopped", {"code": code})
            self._fail_all(P.E_WORKER_EXITED, "engine worker stopped", lost=True, worker=w)
            return
        self.status_sink("crashed", {"code": code, "stderr_tail": tail})
        self._fail_all(P.E_WORKER_EXITED, f"engine worker exited unexpectedly (exit code {code})",
                       details={"exit_code": code, "stderr_tail": tail}, lost=True, worker=w)
        if self.auto_restart:
            now = time.time()
            while self.restart_times and now - self.restart_times[0] > self.restart_window_s:
                self.restart_times.popleft()
            if len(self.restart_times) >= self.max_restarts:
                self.status_sink("gave_up", {"restarts": len(self.restart_times)})
                return
            self.restart_times.append(now)
            self.restarts += 1
            threading.Thread(target=self._restart, daemon=True).start()

    def _restart(self):
        try:
            self.start(wait_ready=True)
            self.status_sink("restarted", {"pid": self.pid, "restarts": self.restarts})
        except Exception as e:  # pragma: no cover - reported to UI
            self.status_sink("restart_failed", {"error": str(e)})

    def restart(self, reason: str = "requested") -> None:
        """Kill and restart the worker (e.g. after a timeout)."""
        with self._lock:
            w = self.worker
        if w is not None:
            w.kill()
            self._fail_all(P.E_WORKER_EXITED, f"engine worker restarted ({reason})", lost=True, worker=w)
        self.start(wait_ready=False)

    # ------------------------------------------------------------ messages
    def _on_log(self, level: str, line: str):
        self.log_sink(level, line)

    def _on_message(self, msg: dict):
        kind = msg["kind"]
        if kind == P.EVENT:
            if msg.get("event") == "ready":
                self.ready_info = msg.get("data") or {}
                self._ready.set()
                self.status_sink("ready", self.ready_info)
            elif msg.get("event") == "log":
                self.log_sink("engine", str((msg.get("data") or {}).get("message")))
            return
        rid = msg.get("request_id")
        with self._lock:
            h = self.pending.get(rid)
        if h is None:
            self.log_sink("warning", f"ignoring {kind} for unknown or finished request {rid}")
            return
        if msg.get("project_id") != h.request.project_id or msg.get("scene_revision") != h.request.scene_revision:
            self._finish(h, FAILED, error={"code": P.E_INVALID, "message": "reply does not echo the request identity"})
            return
        if kind == P.ACK:
            h.state = ACKNOWLEDGED
            h.acknowledged_at = time.time()
            h.worker_pid = msg.get("worker_pid")
        elif kind == P.PROGRESS:
            h.progress = float(msg.get("fraction") or 0.0)
            h.message = msg.get("message") or ""
            if h.on_progress:
                h.on_progress(h, msg)
        elif kind == P.RESULT:
            if self._is_stale(h, msg.get("data")):
                self.stale_rejections += 1
                self.log_sink("info", f"rejected stale result of {h.request.operation} "
                              f"(computed for revision {h.request.scene_revision})")
                self._finish(h, STALE, result=msg.get("data"))
            else:
                self._finish(h, COMPLETED, result=msg.get("data"))
        elif kind == P.FAILURE:
            err = msg.get("error") or {}
            self._finish(h, CANCELLED if err.get("code") == P.E_CANCELLED else FAILED, error=err)

    def _is_stale(self, h: RequestHandle, data) -> bool:
        s = h.staleness
        if s == "none":
            return False
        if callable(s):
            return bool(s(h, data))
        if self.revision_provider is None:
            return False
        current = self.revision_provider(h.request.project_id)
        if current is None:
            return True                         # project closed / replaced
        if s == "project":
            return False
        return current != h.request.scene_revision

    def _finish(self, h: RequestHandle, state: str, result=None, error=None):
        with self._lock:
            if h.done:
                return
            h.state = state
            h.result = result
            h.error = error
            h.finished_at = time.time()
            self.pending.pop(h.request_id, None)
            self.history.append(h)
        h._event.set()
        if h.on_done:
            try:
                h.on_done(h)
            except Exception as e:  # never let a UI callback kill the reader thread
                self.log_sink("error", f"result callback failed: {e!r}")

    def _fail_all(self, code: str, message: str, details=None, lost: bool = False, worker=None):
        with self._lock:
            handles = [h for h in self.pending.values() if worker is None or h._worker is worker]
        for h in handles:
            self._finish(h, LOST if lost else FAILED, error={"code": code, "message": message, "details": details})

    # ------------------------------------------------------------ requests
    def submit(self, operation: str, params: dict, project_id: str, scene_revision: int, *, staleness="scene",
               on_done: Callable | None = None, on_progress: Callable | None = None) -> RequestHandle:
        req = P.make_request(new_id("request"), project_id, scene_revision, operation, params)
        h = RequestHandle(req, staleness, on_done, on_progress)
        with self._lock:
            if not self.alive:
                self.start(wait_ready=False)
            self.pending[req.request_id] = h
            h._worker = self.worker
            ok = self.worker.send(req.to_wire())
        if not ok:
            self._finish(h, LOST, error={"code": P.E_WORKER_EXITED, "message": "engine worker is not running"})
        return h

    def cancel(self, h: RequestHandle) -> None:
        if h.done:
            return
        if self.worker is not None:
            self.worker.send({"protocol": P.PROTOCOL, "kind": P.CANCEL, "request_id": h.request_id})

    def call(self, operation: str, params: dict, project_id: str, scene_revision: int, timeout: float | None = 300.0,
             staleness="none", on_progress=None) -> Any:
        """Synchronous request. Raises EngineError on failure/timeout and
        StaleResultError if the result was rejected as stale."""
        h = self.submit(operation, params, project_id, scene_revision, staleness=staleness, on_progress=on_progress)
        if not h.wait(timeout):
            self.cancel(h)
            if not h.wait(5.0):
                self.restart(reason=f"{operation} timed out")
            raise EngineError(P.E_TIMEOUT, f"{operation} did not finish within {timeout:.0f}s")
        if h.state == COMPLETED:
            return h.result
        if h.state == STALE:
            raise StaleResultError("stale_result", f"{operation} result was computed for an older scene revision")
        err = h.error or {}
        raise EngineError(err.get("code", P.E_ENGINE), err.get("message", h.state), err.get("details"))

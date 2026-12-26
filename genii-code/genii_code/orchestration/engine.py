"""Accepts instructions, runs each as a job, and keeps one job per project at a time."""

from __future__ import annotations

import fcntl
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import psutil

from genii_code.config import Settings
from genii_code.core.models import Event, Job, Mode, now
from genii_code.llm.base import ModelError
from genii_code.orchestration.events import EventBus
from genii_code.orchestration.policy import Approvals, Cancelled, Declined
from genii_code.orchestration.run import NeedsInput, Run
from genii_code.project.project import Project, ProjectError
from genii_code.project.store import Store
from genii_code.project.workspace import WorkspaceError
from genii_code.version_control.git import GitError

ACTIVE = ("queued", "running", "waiting")


def _identity(pid: int) -> str | None:
    """A process id with its start time; ids alone are reused."""
    try:
        return f"{pid}@{psutil.Process(pid).create_time():.0f}"
    except psutil.Error:
        return None


class ProjectLock:
    """One job at a time per project, also when the web interface and the command line run side by side."""

    def __init__(self, path: Path) -> None:
        self._path, self._inner, self._handle = path, threading.Lock(), None

    def acquire(self, blocking: bool = True) -> bool:
        if not self._inner.acquire(blocking):
            return False
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = self._path.open("w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            handle.close()
            self._inner.release()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle:
            self._handle.close()
            self._handle = None
        self._inner.release()

    def locked(self) -> bool:
        if self.acquire(blocking=False):
            self.release()
            return False
        return True

    def __enter__(self) -> None:
        self.acquire()

    def __exit__(self, *_: object) -> None:
        self.release()


class Engine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = Store(settings.database_url)
        self.bus = EventBus(self.store)
        self.approvals = Approvals(self.store, self.bus)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="genii-job")
        self._runs: dict[str, Run] = {}
        self._futures: dict[str, Future[None]] = {}
        self._locks: dict[str, ProjectLock] = {}
        self._guard = threading.Lock()
        self._worker = _identity(os.getpid())
        self._recover()

    def _recover(self) -> None:
        """Jobs whose process has ended are over; say so instead of showing them as running."""
        for job in self.store.jobs(status=ACTIVE, limit=1000):
            if job.worker and job.worker == _identity(int(job.worker.split("@")[0])):
                continue
            job.status, job.finished_at = "interrupted", now()
            job.summary = "GENII CODE was stopped while this job was running. Files are as the last finished step left them; earlier checkpoints are available."
            self.store.save_job(job)
            self.approvals.expire(job.id)

    def close(self) -> None:
        for run in list(self._runs.values()):
            run.cancelled.set()
        self._pool.shutdown(wait=True, cancel_futures=True)
        self.store.close()

    # ------------------------------------------------------------------ projects

    def project(self, slug: str) -> Project:
        if slug not in {p["slug"] for p in self.store.projects()}:
            raise ProjectError(f"No such project: {slug}")
        return Project(slug, self.settings)

    def lock(self, slug: str) -> ProjectLock:
        """Held while a job changes or builds a project."""
        with self._guard:
            return self._locks.setdefault(slug, ProjectLock(self.settings.home / "locks" / slug))

    def busy(self, slug: str) -> bool:
        return self.lock(slug).locked()

    def delete_project(self, slug: str) -> None:
        lock = self.lock(slug)
        if not lock.acquire(blocking=False):
            raise ProjectError("A job is working on this project.")
        try:
            self.project(slug).remove()
            self.store.remove_project(slug)
        finally:
            lock.release()

    # ------------------------------------------------------------------ jobs

    def submit(self, instruction: str, project: str | None = None, mode: Mode = Mode.ASSISTED) -> Job:
        instruction = instruction.strip()
        if not instruction:
            raise ValueError("The instruction is empty.")
        if project is not None:
            self.project(project)
        job = Job(project=project, instruction=instruction[:20_000], mode=mode, worker=self._worker)
        self.store.save_job(job)
        run = Run(self, job)
        self._runs[job.id] = run
        self.bus.publish(Event(job_id=job.id, project=project, type="job.created", message=instruction, data={"mode": mode.value}))
        self._futures[job.id] = self._pool.submit(self._execute, run)
        return job

    def cancel(self, job_id: str) -> None:
        run = self._runs.get(job_id)
        if run is None:
            raise KeyError(job_id)
        run.cancelled.set()

    def wait(self, job_id: str, timeout: float | None = None) -> Job:
        future = self._futures.get(job_id)
        if future:
            future.result(timeout)
        job = self.store.job(job_id)
        assert job is not None
        return job

    def _execute(self, run: Run) -> None:
        from genii_code.orchestration.pipeline import Pipeline

        job, status = run.job, "completed"
        lock = self.lock(job.project) if job.project else None
        if lock:
            lock.acquire()
        try:
            run.check()
            job.started_at = now()
            run.save("running")
            run.start_clock()
            status = Pipeline(run).execute()
        except NeedsInput as question:
            status, job.summary = "needs_input", str(question)
        except Declined as reason:
            status, job.summary = "cancelled", str(reason)
        except Cancelled:
            status = "cancelled"
            job.summary = f"Stopped after {self.settings.max_job_seconds} seconds, the limit for one job." if run.timed_out else "Cancelled."
        except (ModelError, ProjectError, WorkspaceError, GitError, ValueError) as exc:
            status, job.error, job.summary = "failed", str(exc), str(exc)
        except Exception as exc:
            import traceback

            status, job.error = "failed", traceback.format_exc()[-6000:]
            job.summary = f"GENII CODE itself failed: {type(exc).__name__}: {exc}"
        finally:
            run.stop_clock()
            for step in job.result.get("steps", []):
                if step["state"] == "running":
                    step["state"] = "stopped"
            job.finished_at = now()
            try:
                if job.project:
                    self.store.touch(job.project)
                run.save(status)
                run.emit("job.finished", job.summary, status=status)
            finally:
                self._runs.pop(job.id, None)
                if lock:
                    lock.release()

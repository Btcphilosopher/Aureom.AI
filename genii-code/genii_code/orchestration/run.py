"""The state of one job while it runs: events, steps, approvals, time limit."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from genii_code.agents.bus import MessageBus
from genii_code.core.models import Event, ExecutionRecord, Job, Mode, TestReport, now
from genii_code.orchestration.policy import ACTIONS, ALLOW, DENY, Cancelled, Declined, decide
from genii_code.project.project import Project
from genii_code.testing.evidence import Ledger

if TYPE_CHECKING:
    from genii_code.orchestration.engine import Engine


class NeedsInput(Exception):
    """The instruction cannot be carried out without an answer from the user."""


class Run:
    def __init__(self, engine: Engine, job: Job) -> None:
        self.engine, self.job = engine, job
        self.store, self.settings = engine.store, engine.settings
        self.project: Project | None = None
        self.cancelled = threading.Event()
        self.timed_out = False
        self.bus = MessageBus(self.store, lambda: self.job.project, self.emit)
        self._remaining = float(self.settings.max_job_seconds)
        self._timer: threading.Timer | None = None
        self._resumed_at = 0.0
        self._lock = threading.Lock()

    @property
    def mode(self) -> Mode:
        return self.job.mode

    @property
    def result(self) -> dict[str, Any]:
        return self.job.result

    @property
    def ledger(self) -> Ledger:
        assert self.project is not None
        return Ledger(self.project, self.store)

    # ------------------------------------------------------------------ time limit

    def start_clock(self) -> None:
        self._resumed_at = time.monotonic()
        self._timer = threading.Timer(max(0.0, self._remaining), self._expire)
        self._timer.daemon = True
        self._timer.start()

    def stop_clock(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
            self._remaining -= time.monotonic() - self._resumed_at

    def _expire(self) -> None:
        self.timed_out = True
        self.cancelled.set()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise Cancelled

    # ------------------------------------------------------------------ events

    def emit(self, type: str, message: str = "", *, agent: str | None = None, transient: bool = False, **data: Any) -> None:
        for key, value in list(data.items()):
            if isinstance(value, ExecutionRecord):
                if self.job.project:
                    self.store.add_record("execution", self.job.project, value)
                view = value.model_dump(mode="json", exclude={"output"})
                view["tail"] = value.output[-4000:]
                data[key] = view
            elif isinstance(value, TestReport):
                data[key] = {"component": value.component, "executed": value.executed, "reason": value.reason, "passed": value.passed, "failed": value.failed, "skipped": value.skipped}
        self.engine.bus.publish(Event(job_id=self.job.id, project=self.job.project, type=type, message=message, agent=agent, data=data), transient=transient)

    def save(self, status: str | None = None) -> None:
        with self._lock:
            if status:
                self.job.status = status
            self.store.save_job(self.job)
        if status:
            self.emit("job.status", status)

    @contextmanager
    def step(self, id: str, title: str, agent: str = "architect") -> Iterator[dict[str, Any]]:
        """One visible stage. The block may put a `detail` into the yielded dictionary."""
        self.check()
        steps = self.result.setdefault("steps", [])
        entry: dict[str, Any] = {"id": id, "title": title, "agent": agent, "state": "running", "started_at": now(), "detail": ""}
        steps.append(entry)
        self.save()
        self.emit("step.started", title, agent=agent, step=id)
        started = time.monotonic()
        try:
            yield entry
        except (Cancelled, Declined):
            entry["state"] = "stopped"
            raise
        except BaseException:
            entry["state"] = "failed"
            raise
        else:
            if entry["state"] == "running":
                entry["state"] = "done"
        finally:
            entry["seconds"] = round(time.monotonic() - started, 1)
            self.save()
            self.emit("step.finished", entry["detail"], agent=agent, step=id, state=entry["state"], seconds=entry["seconds"])

    # ------------------------------------------------------------------ approvals

    def ask(self, action: str, title: str, detail: str = "", **payload: Any) -> None:
        """Return when the action is permitted; raise Declined when it is not."""
        decision = decide(action, self.mode, self.store.policy(self.job.project))
        if decision == DENY:
            raise Declined(f"This project does not allow: {ACTIONS[action].title.lower()}.")
        if decision == ALLOW:
            self.emit("approval.automatic", title, action=action)
            return
        self.stop_clock()
        self.save("waiting")
        try:
            answer = self.engine.approvals.request(self.job, action, title, detail, payload, self.cancelled)
        finally:
            self.save("running")
            self.start_clock()
        if answer.status != "approved":
            raise Declined(f"Not approved: {title}.")

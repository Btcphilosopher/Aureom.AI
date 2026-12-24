"""The rolling 24-hour cycle.

Clock modes (``cycle.mode``):

* ``realtime``    – stage windows are wall-clock times in ``cycle.timezone``; a cycle starts at the start of the
                    first window (00:00 by default) and lasts 24 hours.
* ``accelerated`` – a virtual clock runs ``time_scale`` times faster than the wall clock (time_scale 144 runs a
                    24-hour cycle in 10 minutes); waits and deadlines are honoured in virtual time.
* ``continuous``  – no waiting: stages run back to back and cycles follow each other immediately; each stage's
                    (scaled) window is still its time budget.

Within a cycle:

* the plan is computed at cycle start from the configured windows, the work waiting and measured stage throughput
  (``optimisation.adaptive_scheduler``);
* a stage that finishes early hands its remaining time to the following stages; with ``allow_early_start`` the next
  stage starts at once instead of waiting for its window;
* every stage receives a deadline (its window end) and a stop callback; long stages check both and stop cleanly;
* work is recorded as work units; an interrupted, failed or paused stage skips completed units when resumed;
* pause and resume are control flags in the database, so an operator (CLI, API, dashboard) can pause from another
  process; a pause holds the current stage at its next checkpoint and the remaining stages are re-planned into the
  time left when it resumes;
* a failing stage is recorded with its error and the cycle continues with the next stage — the engine never
  needs a manual restart.
"""

from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from ..common.config import STAGE_ORDER
from ..common.ids import new_id, utcnow
from ..common.logging import get_logger
from ..infrastructure.database import CycleRow, StageRunRow, WorkUnitRow
from ..optimisation.adaptive_scheduler import (
    StagePlan,
    plan_cycle,
    redistribute,
    throughput,
)
from .continual_engine import ContinualEngine, StageContext

log = get_logger("scheduler")

CONTROL_KEY = "scheduler.control"
STATUS_KEY = "scheduler.status"


def aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; everything here is UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=ZoneInfo("UTC"))


class Clock:
    """Maps real time to the cycle's (possibly accelerated) time."""

    def __init__(self, mode: str, time_scale: float = 1.0) -> None:
        self.mode = mode
        self.scale = 1.0 if mode == "realtime" else max(1e-6, float(time_scale))
        self._real0 = time.time()
        self._virtual0 = utcnow()

    def now(self) -> datetime:
        if self.mode == "realtime":
            return utcnow()
        return self._virtual0 + timedelta(seconds=(time.time() - self._real0) * self.scale)

    def real_deadline(self, virtual_end: datetime) -> float:
        return time.time() + max(0.0, (virtual_end - self.now()).total_seconds()) / self.scale

    def real_seconds(self, virtual_seconds: float) -> float:
        return virtual_seconds / self.scale

    def wait_until(self, virtual_time: datetime, stop: threading.Event, poll: float = 1.0) -> None:
        if self.mode == "continuous":
            return
        while not stop.is_set():
            remaining = (virtual_time - self.now()).total_seconds() / self.scale
            if remaining <= 0:
                return
            stop.wait(min(poll, remaining))


class CycleScheduler:
    def __init__(self, rt: Any, engine: ContinualEngine | None = None, mode: str | None = None,
                 time_scale: float | None = None) -> None:
        self.rt = rt
        self.settings = rt.settings
        self.db = rt.db
        self.engine = engine or ContinualEngine(rt)
        cfg = self.settings.cycle
        self.clock = Clock(mode or cfg.mode, time_scale if time_scale is not None else cfg.time_scale)
        self._stop = threading.Event()
        self.hooks: dict[str, list[Any]] = {"before_cycle": [], "after_stage": [], "after_cycle": []}

    # ------------------------------------------------------------------------------------------- control
    def control(self) -> dict[str, Any]:
        return self.db.get_control(CONTROL_KEY, {"paused": False})

    def pause(self, actor: str = "operator", reason: str = "") -> None:
        self.db.set_control(CONTROL_KEY, {"paused": True, "by": actor, "reason": reason, "at": utcnow().isoformat()})
        self.db.audit(actor, "scheduler.pause", "", reason=reason)

    def resume(self, actor: str = "operator") -> None:
        self.db.set_control(CONTROL_KEY, {"paused": False, "by": actor, "at": utcnow().isoformat()})
        self.db.audit(actor, "scheduler.resume", "")

    def request_stop(self) -> None:
        self._stop.set()

    def paused(self) -> bool:
        return bool(self.control().get("paused"))

    def _status(self, **fields: Any) -> None:
        current = self.db.get_control(STATUS_KEY, {})
        current.update(fields, heartbeat=utcnow().isoformat(), virtual_now=self.clock.now().isoformat(),
                       mode=self.clock.mode, time_scale=self.clock.scale)
        self.db.set_control(STATUS_KEY, current)

    # ------------------------------------------------------------------------------------------- planning
    def _cycle_start(self) -> datetime:
        """Start of the cycle containing 'now': the first stage window's start in the configured timezone (realtime),
        or simply now (accelerated / continuous)."""
        now = self.clock.now()
        if self.clock.mode != "realtime":
            return now
        tz = ZoneInfo(self.settings.cycle.timezone)
        local = now.astimezone(tz)
        first = self.settings.cycle.stages[STAGE_ORDER[0]].bounds_hours()[0]
        start = local.replace(hour=int(first) % 24, minute=int(round((first % 1) * 60)), second=0, microsecond=0)
        if start > local:
            start -= timedelta(days=1)
        return start.astimezone(ZoneInfo("UTC"))

    def _new_cycle(self) -> tuple[CycleRow, list[StagePlan]]:
        start = self._cycle_start()
        work = self.engine.estimate_work()
        plans = plan_cycle(self.settings, start, work, throughput(self.db))
        with self.db.session() as s:
            number = int(s.execute(select(func.coalesce(func.max(CycleRow.number), 0))).scalar()) + 1
            cycle = CycleRow(id=new_id("cyc"), number=number, mode=self.clock.mode, status="running",
                             planned_start=plans[0].start, planned_end=plans[-1].end,
                             plan_json={"stages": [p.to_dict() for p in plans], "work": work},
                             config_hash=self.settings.config_hash(), seed=self.settings.seed)
            s.add(cycle)
            for p in plans:
                s.add(StageRunRow(id=new_id("sr"), cycle_id=cycle.id, stage=p.stage, status="pending",
                                  planned_start=p.start, planned_end=p.end))
        self.db.audit("scheduler", "cycle.start", cycle.id, number=number, mode=self.clock.mode)
        return cycle, plans

    def _resumable_cycle(self) -> tuple[CycleRow, list[StagePlan]] | None:
        """A cycle left running or paused by a previous process (crash, restart, pause) is resumed."""
        with self.db.session() as s:
            cycle = s.execute(select(CycleRow).where(CycleRow.status.in_(["running", "paused"]))
                              .order_by(CycleRow.number.desc())).scalars().first()
            if cycle is None:
                return None
            runs = {r.stage: r for r in s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle.id)).scalars()}
        now = self.clock.now()
        remaining = [st for st in STAGE_ORDER if runs.get(st) is None or runs[st].status not in {"completed", "skipped"}]
        if not remaining:
            return None
        # re-plan the unfinished stages into the time left in the cycle, at least their minimum windows
        end = max(aware(cycle.planned_end), now + timedelta(minutes=1))
        total = sum((runs[st].planned_end - runs[st].planned_start).total_seconds() for st in remaining if st in runs)
        plans, cursor = [], now
        span = (end - now).total_seconds()
        for st in STAGE_ORDER:
            r = runs[st]
            if st not in remaining:
                plans.append(StagePlan(st, aware(r.planned_start), aware(r.planned_end), 0, None, 0))
                continue
            length = (r.planned_end - r.planned_start).total_seconds()
            share = span * length / total if total else span / len(remaining)
            plans.append(StagePlan(st, cursor, cursor + timedelta(seconds=share), 0, None, length / 3600))
            cursor += timedelta(seconds=share)
        log.info("resuming cycle %s at stage %s", cycle.number, remaining[0])
        return cycle, plans

    # ------------------------------------------------------------------------------------------- work units
    def _done_units(self, stage_run_id: str) -> set[str]:
        with self.db.session() as s:
            return {k for (k,) in s.execute(select(WorkUnitRow.key).where(WorkUnitRow.stage_run_id == stage_run_id,
                                                                         WorkUnitRow.status == "done"))}

    def _unit_callback(self, stage_run_id: str):
        last = {"t": time.time()}

        def on_unit(key: str, result: dict[str, Any]) -> None:
            now = time.time()
            with self.db.session() as s:
                row = s.execute(select(WorkUnitRow).where(WorkUnitRow.stage_run_id == stage_run_id,
                                                          WorkUnitRow.key == key[:300])).scalars().first()
                if row is None:
                    row = WorkUnitRow(stage_run_id=stage_run_id, key=key[:300])
                    s.add(row)
                row.status = "done"
                row.seconds = now - last["t"]
                row.result_json = result
                row.updated_at = utcnow()
                run = s.get(StageRunRow, stage_run_id)
                run.work_done = (run.work_done or 0) + 1
            last["t"] = now

        return on_unit

    # ------------------------------------------------------------------------------------------- execution
    def _run_stage(self, cycle: CycleRow, plan: StagePlan) -> str:
        with self.db.session() as s:
            run = s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle.id,
                                                      StageRunRow.stage == plan.stage)).scalars().first()
            run_id = run.id
            if run.status in {"completed", "skipped"}:
                return run.status
            run.status = "running"
            run.started_at = run.started_at or utcnow()
            run.planned_start, run.planned_end = plan.start, plan.end
            run.error = None
            # started_at/ended_at are wall-clock; the cycle-clock times place the run on the (accelerated) 24 h axis
            cycle_start = (run.result_json or {}).get("_clock", {}).get("start") or self.clock.now().isoformat()
        self._status(cycle_id=cycle.id, cycle_number=cycle.number, stage=plan.stage, stage_status="running",
                     stage_deadline=plan.end.isoformat())
        deadline = self.clock.real_deadline(plan.end)

        def should_stop() -> bool:
            return self._stop.is_set() or self.paused()

        ctx = StageContext(cycle.id, cycle.number, deadline, should_stop, self._done_units(run_id),
                           self._unit_callback(run_id))
        started = time.time()
        cpu0 = time.process_time()
        status, error, result = "completed", None, {}
        try:
            result = self.engine.run_stage(plan.stage, ctx) or {}
            if isinstance(result, dict) and result.get("status") == "paused" or (should_stop() and self.paused()):
                status = "paused"
        except Exception as exc:  # noqa: BLE001 - one stage failing must not stop the cycle
            status, error = "failed", f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=6)}"
            log.error("stage %s failed: %s", plan.stage, exc)
        seconds = time.time() - started
        with self.db.session() as s:
            run = s.get(StageRunRow, run_id)
            run.status = status
            run.ended_at = utcnow() if status != "paused" else None
            run.compute_seconds = (run.compute_seconds or 0.0) + seconds
            summary = _summarise(result)
            summary["_clock"] = {"start": cycle_start,
                                 "end": self.clock.now().isoformat() if status != "paused" else None}
            run.result_json = summary
            run.error = error
            run.work_total = max(run.work_total or 0, run.work_done or 0)
        self.db.record_metrics({f"stage.{plan.stage}.seconds": seconds,
                                f"stage.{plan.stage}.cpu_seconds": time.process_time() - cpu0},
                               cycle.id, plan.stage)
        sample = self.rt.resources.sample()
        self.db.record_metrics({"resources.memory_fraction": sample.memory_fraction,
                                "resources.process_rss_mb": sample.process_rss_bytes / 1e6,
                                "resources.cpu_percent": sample.cpu_percent}, cycle.id, plan.stage)
        self.db.audit("scheduler", f"stage.{status}", run_id, stage=plan.stage, cycle=cycle.number,
                      seconds=round(seconds, 3))
        for hook in self.hooks["after_stage"]:
            hook(cycle, plan.stage, status, result)
        return status

    def run_cycle(self) -> dict[str, Any]:
        resumed = self._resumable_cycle()
        cycle, plans = resumed if resumed else self._new_cycle()
        for hook in self.hooks["before_cycle"]:
            hook(cycle)
        with self.db.session() as s:
            s.get(CycleRow, cycle.id).status = "running"
        outcome: dict[str, str] = {}
        i = 0
        while i < len(plans):
            plan = plans[i]
            if self._stop.is_set():
                break
            if self.paused():
                self._hold(cycle)
                if self._stop.is_set():
                    break
                plans = self._replan_after_pause(cycle, plans, i)
                continue
            if not self.settings.cycle.allow_early_start:
                self.clock.wait_until(plan.start, self._stop)
            status = self._run_stage(cycle, plan)
            outcome[plan.stage] = status
            if status == "paused":
                continue  # loop: _hold until resumed, then rerun the stage (completed units are skipped)
            now = self.clock.now()
            if now < plan.end:
                plans = redistribute(plans, plan.stage, now)
            elif now > plan.end and i + 1 < len(plans):
                # overran its window: fit the remaining stages into the time left in the cycle
                plans = self._replan_after_pause(cycle, plans, i + 1)
            i += 1
        final = "completed" if all(outcome.get(st) in {"completed", "skipped"} for st in STAGE_ORDER) else (
            "stopped" if self._stop.is_set() else "completed_with_errors")
        with self.db.session() as s:
            row = s.get(CycleRow, cycle.id)
            row.status = "completed" if not self._stop.is_set() else "paused"
            row.ended_at = utcnow() if not self._stop.is_set() else None
        self._status(cycle_id=cycle.id, cycle_number=cycle.number, stage=None, stage_status=final)
        self.db.audit("scheduler", "cycle.end", cycle.id, status=final)
        for hook in self.hooks["after_cycle"]:
            hook(cycle, outcome)
        if not self._stop.is_set() and self.clock.mode != "continuous":
            self.clock.wait_until(plans[-1].end, self._stop)
        return {"cycle_id": cycle.id, "number": cycle.number, "status": final, "stages": outcome}

    def _hold(self, cycle: CycleRow) -> None:
        with self.db.session() as s:
            s.get(CycleRow, cycle.id).status = "paused"
        self._status(cycle_id=cycle.id, stage_status="paused")
        while self.paused() and not self._stop.is_set():
            self._stop.wait(self.settings.cycle.idle_poll_seconds)
        with self.db.session() as s:
            s.get(CycleRow, cycle.id).status = "running"

    def _replan_after_pause(self, cycle: CycleRow, plans: list[StagePlan], index: int) -> list[StagePlan]:
        """Fit the remaining stages into the time left, keeping their relative lengths."""
        now = self.clock.now()
        end = plans[-1].end
        rest = plans[index:]
        span = max((end - now).total_seconds(), 60.0 * len(rest))
        total = sum((p.end - p.start).total_seconds() for p in rest) or 1.0
        cursor = now
        for p in rest:
            length = (p.end - p.start).total_seconds()
            p.start, p.end = cursor, cursor + timedelta(seconds=span * length / total)
            cursor = p.end
        return plans

    def run(self, cycles: int | None = None, before_cycle: Any = None) -> list[dict[str, Any]]:
        """Run cycles until ``cycles`` have completed or a stop is requested."""
        results = []
        self.rt.resources.start()
        done = threading.Event()

        def heartbeat() -> None:
            # keeps the status fresh for the dashboard while a long stage runs (virtual time, progress)
            while not done.wait(5.0):
                try:
                    self._status()
                except Exception:  # noqa: BLE001 - telemetry must not affect the cycle
                    pass

        beat = threading.Thread(target=heartbeat, name="scheduler-heartbeat", daemon=True)
        beat.start()
        try:
            while not self._stop.is_set() and (cycles is None or len(results) < cycles):
                if before_cycle is not None:
                    before_cycle(len(results) + 1)
                results.append(self.run_cycle())
        finally:
            done.set()
            self.rt.resources.stop()
        return results


def _summarise(result: Any, limit: int = 60000) -> dict[str, Any]:
    """Stage results are stored for the dashboard; very large payloads are trimmed to their scalar fields."""
    import json

    if not isinstance(result, dict):
        return {"value": str(result)[:1000]}
    text = json.dumps(result, default=str)
    if len(text) <= limit:
        return json.loads(text)
    return {k: v for k, v in json.loads(text).items() if isinstance(v, (int, float, str, bool)) or v is None} | \
        {"truncated": True}

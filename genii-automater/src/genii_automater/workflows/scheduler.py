"""The clock: starts scheduled and triggered runs, and picks up interrupted ones."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta

from sqlalchemy import select, update

from ..core.errors import GeniiError
from ..core.orchestrator import Orchestrator, next_time
from ..core.runtime import Runtime
from ..security.permissions import Identity
from ..storage.models import Automation, User, utcnow
from .recovery import apply_retention, expire_approvals, orphans
from .triggers import poll

log = logging.getLogger("genii.scheduler")


class Scheduler:
    """Several schedulers may run at once; each due time is claimed by exactly one of them."""

    def __init__(self, runtime: Runtime, orchestrator: Orchestrator) -> None:
        self.rt, self.orc = runtime, orchestrator
        self._task: asyncio.Task[None] | None = None
        self._cleaned = None  # type: ignore[var-annotated]

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # one bad pass must not end scheduling
                log.exception("scheduler pass failed")
            await asyncio.sleep(self.rt.settings.scheduler_seconds)

    async def tick(self) -> dict[str, int]:
        started = self.run_due()
        started += await self.run_triggers()
        for execution_id in orphans(self.rt):
            self.orc.dispatcher.dispatch(execution_id)
        lapsed = expire_approvals(self.rt)
        now = utcnow()
        if self._cleaned is None or now - self._cleaned > timedelta(hours=24):
            self._cleaned = now
            await asyncio.to_thread(apply_retention, self.rt)
        return {"started": started, "lapsed": len(lapsed)}

    def _owner(self, row: Automation) -> Identity | None:
        with self.rt.db.session() as s:
            u = s.get(User, row.owner_id)
            return Identity.for_role(u.id, u.org_id, u.role, u.name, u.email) if u and not u.disabled else None

    def _begin(self, row: Automation, trigger: str, **kw: object) -> bool:
        owner = self._owner(row)
        try:
            if owner is None:
                raise GeniiError("the owner's account is disabled")
            self.orc.start(owner, row.id, trigger=trigger, **kw)  # type: ignore[arg-type]
            return True
        except GeniiError as exc:
            self.rt.audit.record(
                row.org_id, "genii", "execution.not_started", automation_id=row.id, trigger=trigger, reason=exc.message
            )
            log.warning("automation %s was due but could not start: %s", row.id, exc.message)
            return False

    def run_due(self) -> int:
        now = utcnow()
        with self.rt.db.session() as s:
            due = list(
                s.scalars(
                    select(Automation).where(
                        Automation.next_run_at <= now, Automation.enabled, Automation.archived.is_(False)
                    )
                )
            )
        started = 0
        for row in due:
            assert row.schedule_cron and row.next_run_at
            # After downtime only one run starts; missed times are recorded, not replayed.
            following = next_time(row.schedule_cron, row.schedule_tz, now)
            with self.rt.db.session() as s:
                claimed = s.execute(update(Automation).where(Automation.id == row.id, Automation.next_run_at == row.next_run_at).values(next_run_at=following, updated_at=Automation.updated_at))  # fmt: skip
                if not claimed.rowcount:  # type: ignore[attr-defined]
                    continue
                late = (now - row.next_run_at).total_seconds()
                if late > 3600:
                    self.rt.audit.record(
                        row.org_id,
                        "genii",
                        "schedule.late",
                        session=s,
                        automation_id=row.id,
                        due=row.next_run_at.isoformat(),
                        seconds=round(late),
                    )
            started += self._begin(row, "schedule", event={"kind": "schedule", "due": row.next_run_at.isoformat()})
        return started

    async def run_triggers(self) -> int:
        with self.rt.db.session() as s:
            rows = [
                r
                for r in s.scalars(
                    select(Automation).where(
                        Automation.enabled, Automation.plan_approved, Automation.archived.is_(False)
                    )
                )
                if r.trigger
            ]
        started = 0
        for row in rows:
            try:
                events, state = await poll(self.rt, row)
            except GeniiError as exc:
                log.warning("trigger of %s could not be checked: %s", row.id, exc.message)
                continue
            if state == (row.trigger_state or {}) and row.trigger_state is not None:
                continue
            with self.rt.db.session() as s:
                # Remember first: a crash may miss an event but never handles one twice.
                s.execute(
                    update(Automation)
                    .where(Automation.id == row.id)
                    .values(trigger_state=state, updated_at=Automation.updated_at)
                )
            name = (row.trigger or {}).get("input")
            for e in events:
                started += self._begin(row, str(e["kind"]), inputs={name: e["value"]} if name else None, event=e)
        return started

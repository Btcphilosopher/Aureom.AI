"""Claiming work. Any number of workers can share the queue; a job of a lost worker comes back when its lease ends."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import and_, or_, select, update

from genii_energy.db.base import Database, now
from genii_energy.db.tables import Job

MAX_ATTEMPTS = 3


def claim(db: Database, worker: str, lease_seconds: int, kinds: tuple[str, ...] = ()) -> tuple[str, str, str, str] | None:
    """Take the oldest open job: (job, organisation, kind, target)."""
    with db.session() as s:
        ready = or_(Job.state == "queued", and_(Job.state == "running", Job.lease_until < now()))
        q = select(Job).where(ready).order_by(Job.created_at).limit(1)
        if kinds:
            q = q.where(Job.kind.in_(kinds))
        job = s.scalar(q.with_for_update(skip_locked=True) if db.postgres else q)
        if job is None:
            return None
        if job.attempts >= MAX_ATTEMPTS:
            job.state, job.error, job.finished_at = "failed", "The worker was lost three times while doing this", now()
            return ("", job.organisation_id, job.kind, job.target_id)
        # The guard decides when two workers read the same row, as SQLite allows.
        taken = s.execute(
            update(Job)
            .where(Job.id == job.id, Job.state == job.state, Job.attempts == job.attempts)
            .values(state="running", worker=worker, lease_until=now() + timedelta(seconds=lease_seconds), attempts=job.attempts + 1)
            .execution_options(synchronize_session=False)
        )
        if taken.rowcount != 1:  # type: ignore[attr-defined]
            return None
        return job.id, job.organisation_id, job.kind, job.target_id


def renew(db: Database, job_id: str, worker: str, lease_seconds: int) -> bool:
    """Keep a job. False when another worker has it now."""
    with db.session() as s:
        done = s.execute(update(Job).where(Job.id == job_id, Job.worker == worker, Job.state == "running").values(lease_until=now() + timedelta(seconds=lease_seconds)))
        return done.rowcount == 1  # type: ignore[attr-defined]


def finish(db: Database, job_id: str, worker: str, error: str = "") -> None:
    with db.session() as s:
        s.execute(update(Job).where(Job.id == job_id, Job.worker == worker).values(state="failed" if error else "done", error=error, finished_at=now(), lease_until=None))

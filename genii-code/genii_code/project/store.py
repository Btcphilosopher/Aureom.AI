"""Persistence of projects, jobs, events, approvals and records, in SQLite or PostgreSQL."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import JSON, Index, Integer, String, Text, create_engine, delete, event, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from genii_code.core.models import Approval, Event, Job, new_id, now


class Base(DeclarativeBase):
    pass


class ProjectRow(Base):
    __tablename__ = "projects"
    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[str] = mapped_column(String(32))
    #: Permissions the user granted for this project, by action. Kept here and not in the repository, which is untrusted.
    policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class JobRow(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    project: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    created_at: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class EventRow(Base):
    __tablename__ = "events"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)
    project: Mapped[str | None] = mapped_column(String(64), index=True)
    at: Mapped[str] = mapped_column(String(32))
    type: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str | None] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class ApprovalRow(Base):
    __tablename__ = "approvals"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class RecordRow(Base):
    """Executions, test reports, evidence, agent messages, scans and benchmarks."""

    __tablename__ = "records"
    number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    project: Mapped[str] = mapped_column(String(64))
    component: Mapped[str | None] = mapped_column(String(100))
    at: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    __table_args__ = (Index("records_lookup", "project", "kind", "component"),)


class Store:
    def __init__(self, url: str) -> None:
        if url.startswith("sqlite:///"):
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        self._engine = create_engine(url, pool_pre_ping=True)
        if self._engine.dialect.name == "sqlite":

            @event.listens_for(self._engine, "connect")
            def _pragmas(connection, _record) -> None:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA busy_timeout = 15000")

        Base.metadata.create_all(self._engine)
        self._session = sessionmaker(self._engine, expire_on_commit=False)

    def close(self) -> None:
        self._engine.dispose()

    def _begin(self) -> Session:
        return self._session.begin()  # type: ignore[return-value]

    # ------------------------------------------------------------------ projects

    def add_project(self, slug: str, title: str) -> None:
        with self._begin() as session:
            row = session.get(ProjectRow, slug)
            if row:
                row.title, row.updated_at = title, now()
            else:
                session.add(ProjectRow(slug=slug, title=title, created_at=now(), updated_at=now(), policy={}))

    def touch(self, slug: str) -> None:
        with self._begin() as session:
            if row := session.get(ProjectRow, slug):
                row.updated_at = now()

    def projects(self) -> list[dict]:
        with self._session() as session:
            rows = session.scalars(select(ProjectRow).order_by(ProjectRow.updated_at.desc())).all()
            return [{"slug": r.slug, "title": r.title, "created_at": r.created_at, "updated_at": r.updated_at, "policy": r.policy} for r in rows]

    def policy(self, slug: str | None) -> dict[str, str]:
        if slug is None:
            return {}
        with self._session() as session:
            row = session.get(ProjectRow, slug)
            return dict(row.policy) if row else {}

    def set_policy(self, slug: str, policy: dict[str, str]) -> None:
        with self._begin() as session:
            if row := session.get(ProjectRow, slug):
                row.policy = policy

    def remove_project(self, slug: str) -> None:
        with self._begin() as session:
            for table in (EventRow, JobRow, RecordRow):
                session.execute(delete(table).where(table.project == slug))
            session.execute(delete(ProjectRow).where(ProjectRow.slug == slug))

    # ------------------------------------------------------------------ jobs and events

    def save_job(self, job: Job) -> None:
        with self._begin() as session:
            data = job.model_dump(mode="json")
            row = session.get(JobRow, job.id)
            if row:
                row.project, row.status, row.data = job.project, job.status, data
            else:
                session.add(JobRow(id=job.id, project=job.project, status=job.status, created_at=job.created_at, data=data))

    def job(self, job_id: str) -> Job | None:
        with self._session() as session:
            row = session.get(JobRow, job_id)
            return Job.model_validate(row.data) if row else None

    def jobs(self, project: str | None = None, *, status: Iterable[str] | None = None, limit: int = 100) -> list[Job]:
        query = select(JobRow).order_by(JobRow.created_at.desc()).limit(limit)
        if project is not None:
            query = query.where(JobRow.project == project)
        if status is not None:
            query = query.where(JobRow.status.in_(list(status)))
        with self._session() as session:
            return [Job.model_validate(r.data) for r in session.scalars(query)]

    def add_event(self, item: Event) -> Event:
        with self._begin() as session:
            row = EventRow(job_id=item.job_id, project=item.project, at=item.at, type=item.type, agent=item.agent, message=item.message, data=item.data)
            session.add(row)
            session.flush()
            item.seq = row.seq
        return item

    def events(self, *, project: str | None = None, job_id: str | None = None, after: int = 0, limit: int = 2000) -> list[Event]:
        """The latest `limit` events after a sequence number, oldest first."""
        query = select(EventRow).where(EventRow.seq > after).order_by(EventRow.seq.desc()).limit(limit)
        if project is not None:
            query = query.where(EventRow.project == project)
        if job_id is not None:
            query = query.where(EventRow.job_id == job_id)
        with self._session() as session:
            return [Event(seq=r.seq, job_id=r.job_id, project=r.project, at=r.at, type=r.type, agent=r.agent, message=r.message, data=r.data) for r in reversed(session.scalars(query).all())]

    def last_event(self) -> int:
        with self._session() as session:
            return session.scalar(select(func.max(EventRow.seq))) or 0

    # ------------------------------------------------------------------ approvals

    def save_approval(self, approval: Approval) -> None:
        with self._begin() as session:
            data = approval.model_dump(mode="json")
            row = session.get(ApprovalRow, approval.id)
            if row:
                row.status, row.data = approval.status, data
            else:
                session.add(ApprovalRow(id=approval.id, job_id=approval.job_id, status=approval.status, data=data))

    def approval(self, approval_id: str) -> Approval | None:
        with self._session() as session:
            row = session.get(ApprovalRow, approval_id)
            return Approval.model_validate(row.data) if row else None

    def approvals(self, *, status: str | None = None, job_id: str | None = None) -> list[Approval]:
        query = select(ApprovalRow)
        if status:
            query = query.where(ApprovalRow.status == status)
        if job_id:
            query = query.where(ApprovalRow.job_id == job_id)
        with self._session() as session:
            return sorted((Approval.model_validate(r.data) for r in session.scalars(query)), key=lambda a: a.created_at)

    # ------------------------------------------------------------------ records

    def add_record(self, kind: str, project: str, item: BaseModel | dict, *, component: str | None = None) -> None:
        data = item.model_dump(mode="json") if isinstance(item, BaseModel) else item
        with self._begin() as session:
            session.add(RecordRow(id=data.get("id") or new_id(kind[:3]), kind=kind, project=project, component=component or data.get("component"), at=data.get("at") or now(), data=data))

    def records(self, kind: str, project: str, *, component: str | None = None, limit: int = 200) -> list[dict]:
        """Newest first."""
        query = select(RecordRow).where(RecordRow.kind == kind, RecordRow.project == project).order_by(RecordRow.number.desc()).limit(limit)
        if component is not None:
            query = query.where(RecordRow.component == component)
        with self._session() as session:
            return [r.data for r in session.scalars(query)]

    def record(self, record_id: str) -> dict | None:
        with self._session() as session:
            row = session.scalars(select(RecordRow).where(RecordRow.id == record_id)).first()
            return row.data if row else None

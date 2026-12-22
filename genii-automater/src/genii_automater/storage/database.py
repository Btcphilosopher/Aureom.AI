"""Database access. SQLite for local use, PostgreSQL in production, through the same models."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from ..core.errors import Conflict


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        kwargs: dict[str, Any] = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        self.engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", _configure_sqlite)
            event.listen(self.engine, "begin", _begin_immediate)
        self._factory = sessionmaker(self.engine, expire_on_commit=False)

    @property
    def is_sqlite(self) -> bool:
        return self.engine.dialect.name == "sqlite"

    def create_all(self) -> None:
        from .models import Base

        Base.metadata.create_all(self.engine)

    def migrate(self, *, automatic: bool = True) -> str:
        """Bring the schema up to date, or say that it is not when ``automatic`` is off. Returns the revision."""
        from alembic import command
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        config = alembic_config()
        head = ScriptDirectory.from_config(config).get_current_head() or ""
        with self.engine.connect() as c, c.begin():
            if not self.is_sqlite:
                c.execute(text("select pg_advisory_xact_lock(7216549)"))  # one migration at a time
            if MigrationContext.configure(c).get_current_revision() == head:
                return head
            if not automatic:
                raise Conflict("the database schema is not up to date; run 'genii-automater migrate' first")
            config.attributes["connection"] = c
            command.upgrade(config, "head")
        return head

    @contextmanager
    def session(self) -> Iterator[Session]:
        """One short transaction: commits on success, rolls back on any error."""
        with self._factory() as session, session.begin():
            yield session

    def dispose(self) -> None:
        self.engine.dispose()


def alembic_config() -> Any:
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return config


def _configure_sqlite(dbapi_connection: Any, _record: Any) -> None:
    dbapi_connection.isolation_level = None  # SQLAlchemy's "begin" event below controls transactions
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


def _begin_immediate(connection: Any) -> None:
    # Taking the write lock up front makes read-then-write sections (leases, the commit ledger,
    # the audit chain) atomic, as SELECT ... FOR UPDATE does on PostgreSQL.
    connection.exec_driver_sql("BEGIN IMMEDIATE")

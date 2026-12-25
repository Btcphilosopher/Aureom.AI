"""Bringing a database to the current schema."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, text

from genii_energy.db.base import Base, Database

LOCK = 844_014_400


def _config(connection: Connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["connection"] = connection
    return config


def upgrade(db: Database, revision: str = "head") -> None:
    """Apply what is missing. Processes that start together wait for each other on PostgreSQL."""
    with db.engine.begin() as c:
        if db.postgres:
            c.execute(text("SELECT pg_advisory_xact_lock(:n)"), {"n": LOCK})
        command.upgrade(_config(c), revision)


def downgrade(db: Database, revision: str) -> None:
    with db.engine.begin() as c:
        command.downgrade(_config(c), revision)


def revise(db: Database, message: str) -> None:
    """Write a new migration from the difference between the tables and the database."""
    with db.engine.begin() as c:
        command.revision(_config(c), message=message, autogenerate=True, rev_id=f"{len(list((Path(__file__).parent / 'migrations' / 'versions').glob('*.py'))) + 1:04d}")


def drift(db: Database) -> list[object]:
    """Differences between the code and the database. Empty when they agree."""
    from genii_energy.db import tables  # noqa: F401

    with db.engine.connect() as c:
        return compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)

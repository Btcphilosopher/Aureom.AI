"""Alembic environment. The connection comes from `genii_energy.db.migrate`."""

from __future__ import annotations

from typing import Any

from alembic import context
from sqlalchemy import JSON

from genii_energy.db import tables  # noqa: F401  Registers every table.
from genii_energy.db.base import Base, UTCDateTime


def render(kind: str, item: Any, _: Any) -> str | bool:
    """Plain types, so that a migration never depends on code that may change later."""
    if kind == "type" and isinstance(item, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    if kind == "type" and isinstance(item, JSON):
        return 'sa.JSON().with_variant(postgresql.JSONB(), "postgresql")'
    return False


context.configure(connection=context.config.attributes["connection"], target_metadata=Base.metadata, render_as_batch=True, render_item=render, compare_type=True)
with context.begin_transaction():
    context.run_migrations()

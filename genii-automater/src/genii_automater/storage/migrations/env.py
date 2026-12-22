"""Used by ``Database.migrate``, which supplies the connection."""

from __future__ import annotations

from typing import Literal

from alembic import context

from genii_automater.storage.models import Base, UTCDateTime


def render(kind: str, item: object, _: object) -> str | Literal[False]:
    """Migrations must not change when the application's own types do."""
    return "sa.DateTime(timezone=True)" if kind == "type" and isinstance(item, UTCDateTime) else False


connection = context.config.attributes["connection"]
context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    render_as_batch=connection.dialect.name == "sqlite",
    render_item=render,
)
with context.begin_transaction():
    context.run_migrations()

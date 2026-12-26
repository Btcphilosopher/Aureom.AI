"""Example rows for demonstrations and tests. All values are invented."""

from __future__ import annotations

import types
import typing
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from @{pkg}.database import Database
from @{pkg}.models import LINKS, TABLES, Record
from @{pkg}.repository import Repository

START = datetime(2025, 1, 1, 8, tzinfo=UTC)


def example(table: str, number: int, links: dict[str, int] | None = None) -> Record:
    """A valid row. Later columns get later times, so rules about their order hold."""
    values: dict[str, Any] = {}
    for index, (name, field) in enumerate(TABLES[table].model_fields.items()):
        if name in LINKS[table]:
            values[name] = (links or {}).get(name)
            continue
        kind = field.annotation
        if isinstance(kind, types.UnionType):
            kind = next(a for a in typing.get_args(kind) if a is not types.NoneType)
        if typing.get_origin(kind) is typing.Literal:
            values[name] = typing.get_args(kind)[0]
        elif kind is str:
            values[name] = f"{name.replace('_', ' ')} {number}"
        elif kind is bool:
            values[name] = False
        elif kind is int:
            values[name] = 10 + number
        elif kind is Decimal:
            values[name] = Decimal(f"{100 + number}.25")
        else:
            moment = START + timedelta(days=30 * number + index)
            values[name] = moment.date() if kind is date else moment
    return TABLES[table](**values)


def create_with_parents(database: Database, table: str, number: int) -> dict[str, Any]:
    """Create a row of `table` and one row in every table it refers to."""
    links = {column: create_with_parents(database, parent, number * 10 + i)["id"] for i, (column, parent) in enumerate(LINKS[table].items()) if parent != table}
    return Repository(database, table).create(example(table, number, links))


def seed(database: Database, rows: int = 3) -> dict[str, int]:
    """Fill every table with a few linked rows. Tables that already hold rows are left alone."""
    created: dict[str, int] = {}
    for table in TABLES:
        repository = Repository(database, table)
        if repository.list(limit=1):
            continue
        parents = {column: [r["id"] for r in Repository(database, parent).list(limit=rows)] for column, parent in LINKS[table].items() if parent != table}
        for number in range(1, rows + 1):
            repository.create(example(table, number, {column: ids[(number - 1) % len(ids)] for column, ids in parents.items() if ids}))
        created[table] = rows
    return created

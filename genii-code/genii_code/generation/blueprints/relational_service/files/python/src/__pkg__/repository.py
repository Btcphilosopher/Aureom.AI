"""Create, read, update and delete for every table.

Table and column names come from `models.py` only; everything a caller supplies is passed as a parameter.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import psycopg
from pydantic import BaseModel

from @{pkg}.database import Database
from @{pkg}.models import TABLES


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    """The change contradicts other rows: a duplicate, or a reference that does not exist or is still used."""


class Invalid(ValueError):
    """The change breaks a rule of the table itself."""


class Repository:
    def __init__(self, database: Database, table: str) -> None:
        if table not in TABLES:
            raise NotFound(f"No such table: {table}")
        self.database, self.table, self.model = database, table, TABLES[table]
        self.columns = list(self.model.model_fields)

    def create(self, record: BaseModel) -> dict[str, Any]:
        values = record.model_dump()
        names, marks = ", ".join(self.columns), ", ".join([self.database.mark] * len(self.columns))
        return self._write(f"INSERT INTO {self.table} ({names}) VALUES ({marks}) RETURNING *", [values[c] for c in self.columns])

    def update(self, row_id: int, record: BaseModel) -> dict[str, Any]:
        values = record.model_dump()
        assignments = ", ".join(f"{c} = {self.database.mark}" for c in self.columns)
        return self._write(f"UPDATE {self.table} SET {assignments} WHERE id = {self.database.mark} RETURNING *", [*(values[c] for c in self.columns), row_id])

    def delete(self, row_id: int) -> None:
        self._write(f"DELETE FROM {self.table} WHERE id = {self.database.mark} RETURNING *", [row_id])

    def get(self, row_id: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(f"SELECT * FROM {self.table} WHERE id = {self.database.mark}", (row_id,)).fetchone()
        if row is None:
            raise NotFound(f"{self.table} has no row {row_id}")
        return self._read(row)

    def list(self, filters: dict[str, Any] | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        unknown = set(filters or {}) - set(self.columns)
        if unknown:
            raise Invalid(f"{self.table} has no column {', '.join(sorted(unknown))}")
        mark = self.database.mark
        where = " AND ".join(f"{column} = {mark}" for column in filters or {})
        sql = f"SELECT * FROM {self.table}{f' WHERE {where}' if where else ''} ORDER BY id LIMIT {mark} OFFSET {mark}"
        with self.database.transaction() as connection:
            try:
                rows = connection.execute(sql, [*(filters or {}).values(), limit, offset]).fetchall()
            except psycopg.DataError as exc:
                raise Invalid("A filter value does not fit the type of its column.") from exc
        return [self._read(row) for row in rows]

    def _write(self, sql: str, values: list[Any]) -> dict[str, Any]:
        try:
            with self.database.transaction() as connection:
                row = connection.execute(sql, [self.database.adapt(v) for v in values]).fetchone()
        except (sqlite3.IntegrityError, psycopg.IntegrityError) as exc:
            text = str(exc)
            if isinstance(exc, psycopg.errors.CheckViolation | psycopg.errors.NotNullViolation) or text.startswith(("CHECK", "NOT NULL")):
                raise Invalid(f"The values break a rule of {self.table}: {text.splitlines()[0]}") from exc
            if isinstance(exc, psycopg.errors.UniqueViolation) or text.startswith("UNIQUE"):
                raise Conflict(f"{self.table} already has a row with this value: {text.splitlines()[-1]}") from exc
            raise Conflict(f"A linked row does not exist, or this row is still in use: {text.splitlines()[-1]}") from exc
        if row is None:
            raise NotFound(f"{self.table} has no such row")
        return self._read(row)

    def _read(self, row: Any) -> dict[str, Any]:
        values = dict(row)
        record = self.model.model_validate({c: values[c] for c in self.columns})
        return {"id": values["id"], **record.model_dump(), "created_at": values["created_at"]}

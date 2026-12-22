"""SQL databases. Values are always bound as parameters, and reads run in a read-only transaction."""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, SecretStr
from sqlalchemy import (
    Column,
    MetaData,
    String,
    Table,
    and_,
    create_engine,
    event,
    func,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import DBAPIError, NoSuchTableError, OperationalError, SQLAlchemyError

from ..core.errors import NotConfigured, OutcomeUnknown, PermissionDenied, TransientError, ValidationFailed
from ..documents.values import json_value
from ..security.permissions import Level, Scope
from .base import CallContext, Connector, Model, OperationSpec

_DESTRUCTIVE = re.compile(r"^\s*(delete|drop|truncate|alter|create|grant|revoke|replace|merge)\b", re.I)
_WRITE = re.compile(r"^\s*(insert|update)\b", re.I)
#: How each database says that a read-only transaction stopped a change.
_READ_ONLY = re.compile(r"read[- ]?only", re.I)
_DRIVERS = {"postgresql": "postgresql+psycopg", "mysql": "mysql+pymysql", "sqlite": "sqlite"}


class DatabaseConfig(Model):
    dialect: Literal["sqlite", "postgresql", "mysql"]
    database: str = Field(description="Database name, or the file path for SQLite")
    host: str = ""
    port: int | None = None
    username: str = ""
    password: SecretStr = SecretStr("")
    max_rows: int = Field(5000, ge=1, le=100_000)


class Statement(Model):
    sql: str = Field(description="One statement with :name placeholders")
    values: dict[str, Any] = Field(default_factory=dict)


class IncompleteRecords(Model):
    table: str
    columns: list[str] = Field(min_length=1, description="Columns in which a blank counts as a gap")


class RecordUpdate(Model):
    table: str
    key: dict[str, Any] = Field(min_length=1, description="Columns and values that identify exactly one record")
    values: dict[str, Any] = Field(min_length=1, description="New values by column")
    expect: dict[str, Any] = Field(
        default_factory=dict, description="What columns must still hold for the change to be made; null means blank"
    )


def _kind(column: Column[Any]) -> str:
    try:
        python = column.type.python_type
    except NotImplementedError:
        return "other"
    names = {str: "text", bool: "checkbox", int: "integer", float: "number", Decimal: "number", date: "date", datetime: "datetime", UUID: "uuid"}  # fmt: skip
    return names.get(python, "other")


def _typed(column: Column[Any], value: Any) -> Any:
    """The value as the column's own type, because databases compare and store a date only with a date."""
    if value is None:
        return None
    kind = _kind(column)
    try:
        if kind == "text":
            return str(value)
        if value == "":
            return None
        if kind == "integer":
            return int(str(value))
        if kind == "number":
            return Decimal(str(value))
        if kind == "date":
            return date.fromisoformat(str(value)[:10])
        if kind == "datetime":
            return datetime.fromisoformat(str(value))
        if kind == "uuid":
            return UUID(str(value))
        if kind == "checkbox":
            return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes")
    except (ValueError, InvalidOperation) as exc:
        raise ValidationFailed(f"'{value}' does not fit the column '{column.name}' ({column.type})") from exc
    return value


def _plain(value: Any) -> Any:
    value = json_value(value)
    return value if value is None or isinstance(value, str | int | float | bool | list | dict) else str(value)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def one_statement(sql: str) -> str:
    """Comments and string literals removed for inspection; more than one statement is refused."""
    bare = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    bare = re.sub(r"'(?:[^']|'')*'", "''", bare)
    if ";" in bare.strip().rstrip(";"):
        raise ValidationFailed("only one statement can run at a time")
    return bare.strip().rstrip(";")


def statement_level(sql: str) -> Level:
    """How consequential a statement is. Unknown kinds count as destructive."""
    bare = one_statement(sql)
    if _WRITE.match(bare):
        # An UPDATE without WHERE rewrites the whole table.
        return Level.MODIFY if re.match(r"insert", bare, re.I) or re.search(r"\bwhere\b", bare, re.I) else Level.COMMIT
    if re.match(r"(select|values|show|explain)\b", bare, re.I):
        return Level.READ
    if re.match(r"with\b", bare, re.I) and not re.search(r"\b(insert|update|delete|merge)\b", bare, re.I):
        return Level.READ
    return Level.COMMIT


class DatabaseConnector(Connector):
    kind, title, category = "database", "SQL database", "Database"
    auth = "Username and password; a file path for SQLite"
    config = DatabaseConfig
    rate = (600, 60.0)
    tested = "Tested against real PostgreSQL and MariaDB servers and SQLite files."

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self._engines: dict[bool, Engine] = {}

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return [
            OperationSpec("query", Level.READ, "Read rows with a SELECT statement", Statement, "rows, columns, row_count", scopes=(Scope.DATA_READ,)),
            OperationSpec("tables", Level.READ, "List tables and columns", Model, "tables", scopes=(Scope.DATA_READ,)),
            OperationSpec("incomplete_records", Level.READ, "Find the records of a table that have gaps", IncompleteRecords, "rows, key, row_count, truncated", scopes=(Scope.DATA_READ,)),
            OperationSpec("update_record", Level.MODIFY, "Change one record, if it still holds what was approved", RecordUpdate, "row_count, before", scopes=(Scope.DATA_WRITE,), undo="update_record"),
            OperationSpec("execute", Level.MODIFY, "Insert rows, or update rows that match a condition", Statement, "row_count", idempotent=False, scopes=(Scope.DATA_WRITE,)),
            OperationSpec("execute_destructive", Level.COMMIT, "Delete rows or change the structure", Statement, "row_count", idempotent=False, scopes=(Scope.DATA_WRITE, Scope.CONNECTOR_COMMIT)),
        ]  # fmt: skip

    def _engine(self, readonly: bool) -> Engine:
        if readonly not in self._engines:
            c: DatabaseConfig = self.cfg
            url: str | URL
            args: dict[str, Any] = {}
            if c.dialect == "sqlite":
                mode = "ro" if readonly else "rw"
                url = f"sqlite:///file:{c.database}?mode={mode}&uri=true"
            else:
                url = URL.create(
                    _DRIVERS[c.dialect],
                    c.username or None,
                    c.password.get_secret_value() or None,
                    c.host,
                    c.port,
                    c.database,
                )
                args = {"connect_timeout": 10}
            try:
                engine = create_engine(url, connect_args=args, pool_pre_ping=True, pool_size=2)
            except ModuleNotFoundError as exc:
                raise NotConfigured(f"the driver for {c.dialect} is not installed ({exc.name})") from exc
            if readonly and c.dialect != "sqlite":
                start = (
                    "SET TRANSACTION READ ONLY" if c.dialect == "postgresql" else "SET SESSION TRANSACTION READ ONLY"
                )
                event.listen(
                    engine,
                    "begin" if c.dialect == "postgresql" else "engine_connect",
                    lambda conn, *_: conn.exec_driver_sql(start),
                )
            self._engines[readonly] = engine
        return self._engines[readonly]

    def _read(self, sql: str, values: dict[str, Any]) -> dict[str, Any]:
        try:
            with self._engine(True).connect() as conn:
                result = conn.execute(text(sql), values)
                rows = result.mappings().fetchmany(self.cfg.max_rows + 1)
                columns = list(result.keys())
        except OperationalError as exc:
            if _READ_ONLY.search(str(exc.orig)):
                raise PermissionDenied("this statement would change data; queries can only read") from exc
            raise TransientError(f"the database did not answer: {str(exc.orig).splitlines()[0]}") from exc
        except SQLAlchemyError as exc:
            message = str(getattr(exc, "orig", exc)).splitlines()[0]
            if _READ_ONLY.search(message):
                raise PermissionDenied("this statement would change data; queries can only read") from exc
            raise ValidationFailed(f"the database refused the query: {message}") from exc
        out = [{k: _plain(v) for k, v in r.items()} for r in rows[: self.cfg.max_rows]]
        return {"rows": out, "columns": columns, "row_count": len(out), "truncated": len(rows) > self.cfg.max_rows}

    # --- records ---

    def _table(self, name: str, columns: list[str]) -> Table:
        schema, _, plain = name.rpartition(".")
        try:
            table = Table(plain, MetaData(), schema=schema or None, autoload_with=self._engine(True), resolve_fks=False)
        except NoSuchTableError as exc:
            raise ValidationFailed(f"there is no table called '{name}'") from exc
        except OperationalError as exc:
            raise TransientError(f"the database did not answer: {str(exc.orig).splitlines()[0]}") from exc
        if unknown := [c for c in columns if c not in table.c]:
            raise ValidationFailed(f"'{name}' has no column called {', '.join(unknown)}")
        return table

    def _tables(self) -> dict[str, Any]:
        i = inspect(self._engine(True))
        tables = {t: self._table(t, []) for t in i.get_table_names()}
        return {
            "tables": {n: [c.name for c in t.columns] for n, t in tables.items()},
            "types": {n: {c.name: _kind(c) for c in t.columns} for n, t in tables.items()},
            "keys": {n: [c.name for c in t.primary_key.columns] for n, t in tables.items()},
        }

    def _incomplete(self, q: IncompleteRecords) -> dict[str, Any]:
        table = self._table(q.table, q.columns)
        key = [c.name for c in table.primary_key.columns]
        if not key:
            raise ValidationFailed(f"'{q.table}' has no primary key, so its records cannot be told apart")
        gaps = [
            or_(c.is_(None), func.trim(c) == "") if isinstance(c.type, String) else c.is_(None)
            for c in (table.c[n] for n in q.columns)
        ]
        with self._engine(True).connect() as conn:
            found = select(table).where(or_(*gaps)).order_by(*table.primary_key.columns)
            rows = conn.execute(found.limit(self.cfg.max_rows + 1)).mappings().all()
        out = [{k: _plain(v) for k, v in r.items()} for r in rows[: self.cfg.max_rows]]
        return {"rows": out, "key": key, "row_count": len(out), "truncated": len(rows) > self.cfg.max_rows}

    def _update_record(self, u: RecordUpdate) -> dict[str, Any]:
        """One record, one transaction: found, compared with what was approved, changed."""
        table = self._table(u.table, [*u.key, *u.values, *u.expect])
        same = and_(*(table.c[k] == _typed(table.c[k], v) for k, v in u.key.items()))
        wanted = {k: _typed(table.c[k], v) for k, v in u.values.items()}

        def holds(row: Any, column: str, value: Any) -> bool:
            now = row[column]
            if _blank(now) or _blank(value):
                return _blank(now) and _blank(value)
            return bool(_plain(now) == _plain(_typed(table.c[column], value)))

        try:
            conn = self._engine(False).connect()
            if self.cfg.dialect == "sqlite":  # it cannot lock one record, so nobody else writes until this is done
                conn.exec_driver_sql("BEGIN IMMEDIATE")
        except OperationalError as exc:
            raise TransientError(f"the database is not available: {str(exc.orig).splitlines()[0]}") from exc
        with conn:
            try:
                rows = conn.execute(select(table).where(same).with_for_update()).mappings().fetchmany(2)
                if len(rows) != 1:
                    raise ValidationFailed(
                        f"{'several records match' if rows else 'no record matches'} {u.key} in '{u.table}'"
                    )
                row = rows[0]
                if all(holds(row, k, v) for k, v in u.values.items()):  # done before an interruption
                    return {"row_count": 0, "before": {}, "unchanged": True}
                if moved := [k for k, v in u.expect.items() if not holds(row, k, v)]:
                    raise ValidationFailed(
                        f"{', '.join(moved)} of {u.key} was changed by someone else in the meantime; nothing was overwritten"
                    )
                before = {k: _plain(row[k]) for k in wanted}
                if conn.execute(update(table).where(same).values(wanted)).rowcount != 1:
                    raise ValidationFailed(f"the record {u.key} could not be changed")
            except DBAPIError as exc:  # the transaction is rolled back, so nothing changed
                raise ValidationFailed(f"the database refused the change: {str(exc.orig).splitlines()[0]}") from exc
            try:
                conn.commit()
            except DBAPIError as exc:
                raise OutcomeUnknown("the connection was lost while the change was being saved") from exc
        return {"row_count": 1, "before": before, "unchanged": False}

    def shown(self, op: OperationSpec, params: dict[str, Any]) -> dict[str, Any]:
        if op.name != "update_record":
            return params
        u = RecordUpdate.model_validate(params)
        own = ("record", "only if")
        same = [f"{k} is {'blank' if _blank(v) else v}" for k, v in u.expect.items()]
        return {
            "record": f"{u.table}, " + ", ".join(f"{k} {v}" for k, v in u.key.items()),
            **{f"{k} (column)" if k in own else k: "blank" if _blank(v) else v for k, v in u.values.items()},
            "only if": "; ".join(same),
        }

    def undo_params(self, op: OperationSpec, params: dict[str, Any], out: dict[str, Any]) -> dict[str, Any] | None:
        if op.name != "update_record" or not out.get("before"):
            return None
        return {"table": params["table"], "key": params["key"], "values": out["before"], "expect": params["values"]}

    def _write(self, sql: str, values: dict[str, Any]) -> dict[str, Any]:
        engine = self._engine(False)
        try:
            conn = engine.connect()
        except OperationalError as exc:
            raise TransientError(f"could not connect to the database: {str(exc.orig).splitlines()[0]}") from exc
        with conn:
            try:
                count = conn.execute(text(sql), values).rowcount
            except DBAPIError as exc:  # the transaction is rolled back, so nothing changed
                raise ValidationFailed(f"the database refused the change: {str(exc.orig).splitlines()[0]}") from exc
            try:
                conn.commit()
            except DBAPIError as exc:
                raise OutcomeUnknown("the connection was lost while the change was being saved") from exc
        return {"row_count": count}

    async def check(self) -> str:
        out = await asyncio.to_thread(self._read, "SELECT 1 AS ok", {})
        return "the database answered a test query" if out["row_count"] else "no answer"

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        spec = self.operation(operation)
        await self.limit.wait()
        if operation == "tables":
            return await asyncio.to_thread(self._tables)
        if operation == "incomplete_records":
            return await asyncio.to_thread(self._incomplete, IncompleteRecords.model_validate(params))
        if operation == "update_record":
            return await asyncio.to_thread(self._update_record, RecordUpdate.model_validate(params))
        s = Statement.model_validate(params)
        needed = statement_level(s.sql)
        if needed > spec.level:
            raise PermissionDenied(
                f"this statement needs level {int(needed)} ({needed.label}); '{operation}' allows level {int(spec.level)}"
            )
        return await asyncio.to_thread(self._read if operation == "query" else self._write, s.sql, s.values)

    async def close(self) -> None:
        for e in self._engines.values():
            e.dispose()

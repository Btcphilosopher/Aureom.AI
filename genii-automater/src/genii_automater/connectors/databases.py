"""SQL databases. Values are always bound as parameters, and reads run in a read-only transaction."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

from pydantic import Field, SecretStr
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError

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
        out = [{k: json_value(v) for k, v in r.items()} for r in rows[: self.cfg.max_rows]]
        return {"rows": out, "columns": columns, "row_count": len(out), "truncated": len(rows) > self.cfg.max_rows}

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
            from sqlalchemy import inspect

            def tables() -> dict[str, Any]:
                i = inspect(self._engine(True))
                return {"tables": {t: [c["name"] for c in i.get_columns(t)] for t in i.get_table_names()}}

            return await asyncio.to_thread(tables)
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

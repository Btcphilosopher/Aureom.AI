"""Connections and migrations for PostgreSQL and SQLite.

The URL chooses the database: `postgresql://user@host/database` for production, `sqlite:///path/to/file.db`
for development and small installations.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from importlib import resources
from typing import Any

import psycopg
from psycopg.rows import dict_row


class MigrationError(RuntimeError):
    pass


class Database:
    def __init__(self, url: str) -> None:
        if url.startswith(("postgresql://", "postgres://")):
            self.dialect, self._target, self.mark = "postgresql", url, "%s"
        elif url.startswith("sqlite:///"):
            self.dialect, self._target, self.mark = "sqlite", url.removeprefix("sqlite:///"), "?"
        else:
            raise ValueError("The database URL must start with postgresql:// or sqlite:///.")

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """A connection whose changes are kept only when the block succeeds."""
        if self.dialect == "postgresql":
            with psycopg.connect(self._target, row_factory=dict_row) as connection:
                yield connection
            return
        connection = sqlite3.connect(self._target, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()

    def adapt(self, value: Any) -> Any:
        """SQLite has no exact decimals and no times: both are stored as text that sorts correctly."""
        if self.dialect == "postgresql":
            return value
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, datetime):
            return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return value.isoformat() if isinstance(value, date) else value

    def migrate(self) -> list[str]:
        """Apply the migrations that are missing, each in its own transaction. Returns their names."""
        applied: list[str] = []
        folder = resources.files(__package__) / "migrations" / self.dialect
        with self.transaction() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, checksum text NOT NULL)")
            known = {row["name"]: row["checksum"] for row in connection.execute("SELECT name, checksum FROM schema_migrations").fetchall()}
        for file in sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name):
            sql = file.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if file.name in known:
                if known[file.name] != checksum:
                    raise MigrationError(f"{file.name} was changed after it had been applied. Add a new migration instead.")
                continue
            with self.transaction() as connection:
                for statement in filter(str.strip, sql.split(";\n")):
                    connection.execute(statement)
                connection.execute(f"INSERT INTO schema_migrations (name, checksum) VALUES ({self.mark}, {self.mark})", (file.name, checksum))
            applied.append(file.name)
        return applied

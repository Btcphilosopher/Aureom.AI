"""PostgreSQL access: pooled connections, explicit transactions, migrations."""
import hashlib
import json
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json, set_json_dumps
from psycopg_pool import ConnectionPool

from .config import settings


def _default(o):
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if isinstance(o, uuid.UUID):
        return str(o)
    raise TypeError(type(o))


def dumps(o) -> str:
    return json.dumps(o, default=_default, ensure_ascii=False)


set_json_dumps(dumps)
_pool: ConnectionPool | None = None
MIGRATIONS = Path(__file__).parent.parent / "migrations"


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(settings().database_url, min_size=1, max_size=settings().pool_size, open=True,
                               kwargs={"row_factory": dict_row, "options": "-c lock_timeout=10s -c statement_timeout=120s -c timezone=Europe/Warsaw"})
    return _pool


def close_pool():
    global _pool
    if _pool:
        _pool.close()
        _pool = None


class Db:
    """One transaction, bound to the acting user, so that every write can be attributed and audited."""

    def __init__(self, conn, user=None, service="core", request_id=None):
        self.conn, self.user, self.service, self.request_id = conn, user, service, request_id
        self._business_date = None

    @property
    def user_id(self):
        return self.user.user_id if self.user else None

    @property
    def today(self) -> date:
        """The bank's business date - not the wall clock."""
        if self._business_date is None:
            self._business_date = self.val("SELECT core.business_date()")
        return self._business_date

    def exec(self, sql, params=()):
        return self.conn.execute(sql, params)

    def all(self, sql, params=()) -> list[dict]:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql, params=()) -> dict | None:
        return self.conn.execute(sql, params).fetchone()

    def need(self, sql, params=()) -> dict:
        row = self.one(sql, params)
        if row is None:
            from .errors import DomainError
            raise DomainError("NOT_FOUND")
        return row

    def val(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return next(iter(row.values())) if row else None

    def insert(self, table: str, **cols):
        """INSERT ... RETURNING *. Table and column names always come from code, never from input."""
        values = [Json(v) if isinstance(v, (dict, list)) and k != "account_ids" else v for k, v in cols.items()]
        return self.one(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING *", values)

    def many(self, sql, rows):
        with self.conn.cursor() as cur:
            cur.executemany(sql, rows)

    def audit(self, action: str, entity_type: str | None = None, entity_id=None, **details):
        u = self.user
        return self.insert("audit.records", user_id=self.user_id, username=u.username if u else None, service=self.service, action=action,
                           entity_type=entity_type, entity_id=None if entity_id is None else str(entity_id), details=details,
                           ip=u.ip if u else None, request_id=self.request_id)["audit_ref"]

    def emit(self, topic: str, key=None, **payload):
        """Write a domain event to the transactional outbox; the worker relays it to the queue."""
        self.exec("INSERT INTO audit.outbox(topic, key, payload) VALUES (%s, %s, %s)", (topic, None if key is None else str(key), Json(payload)))


@contextmanager
def transaction(user=None, service="core", request_id=None, readonly=False):
    with pool().connection() as conn:
        with conn.transaction():
            if readonly:  # one consistent snapshot for multi-query reports
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield Db(conn, user, service, request_id)


def migrate(url: str | None = None) -> list[str]:
    """Apply pending migrations in order. An applied file whose content changed is an error."""
    applied = []
    with psycopg.connect(url or settings().owner_database_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(7000)")
        conn.execute("""CREATE TABLE IF NOT EXISTS public.schema_migrations(
            version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())""")
        done = dict(conn.execute("SELECT version, checksum FROM public.schema_migrations").fetchall())
        for path in sorted(MIGRATIONS.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if path.stem in done:
                if done[path.stem] != checksum:
                    raise RuntimeError(f"migration {path.stem} was modified after it was applied")
                continue
            with conn.transaction():
                conn.execute(sql)
                conn.execute("INSERT INTO public.schema_migrations(version, checksum) VALUES (%s, %s)", (path.stem, checksum))
            applied.append(path.stem)
    return applied

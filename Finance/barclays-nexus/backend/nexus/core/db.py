"""Database engine, session factory and declarative base.

One engine per process. Each request gets one SQLAlchemy session = one database transaction, committed by
the request dependency on success and rolled back on any exception (see ``get_db``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, MetaData, Numeric, create_engine
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from nexus.core.config import get_settings

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Monetary amounts: 28 significant digits, 6 decimal places. Never use float for money.
Money = Numeric(28, 6)
Rate = Numeric(20, 10)

SCHEMAS = ("iam", "audit", "workflow", "platform", "refdata", "crm", "deal")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        Decimal: Money,
        uuid.UUID: UUID(as_uuid=True),
    }


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        s = get_settings()
        _engine = create_engine(
            s.database_url, pool_size=s.db_pool_size, pool_pre_ping=True, echo=s.db_echo, future=True
        )
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False, autoflush=True)
    return _engine


def session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def reset_engine() -> None:
    """Dispose the engine (used by tests that switch databases)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


_post_transaction_hooks: list[Callable[[], None]] = []


def register_post_transaction_hook(hook: Callable[[], None]) -> None:
    """Run ``hook`` after every request transaction ends (commit or rollback), e.g. to write failure audits."""
    if hook not in _post_transaction_hooks:
        _post_transaction_hooks.append(hook)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one transaction per request, committed on success, rolled back on error."""
    db = session_factory()()
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
        for hook in _post_transaction_hooks:
            hook()

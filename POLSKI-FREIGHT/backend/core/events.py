"""Realtime messages through Redis, published only after the transaction commits."""

import json
import logging
import time
import uuid
from typing import Any

import redis
from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

from backend.core.config import settings
from backend.core.errors import ApiError

log = logging.getLogger(__name__)
client = redis.Redis.from_url(settings().redis_url, socket_connect_timeout=2, socket_timeout=2)


def channel(company_id: uuid.UUID | str) -> str:
    return f"pf:company:{company_id}"


def publish(db: Session, company_ids: set[uuid.UUID | None], message: dict[str, Any]) -> None:
    db.info.setdefault("outbox", []).extend((channel(c), json.dumps(message, default=str)) for c in company_ids if c)


# SQLAlchemy raises these events for savepoints too. Nothing may leave before the outer commit,
# and a rolled-back savepoint takes only its own messages with it.
@event.listens_for(Session, "after_transaction_create")
def _mark(session: Session, transaction: SessionTransaction) -> None:
    if transaction.nested:
        session.info.setdefault("savepoints", []).append(len(session.info.get("outbox", [])))


@event.listens_for(Session, "after_transaction_end")
def _unmark(session: Session, transaction: SessionTransaction) -> None:
    if transaction.nested:
        session.info["savepoints"].pop()


@event.listens_for(Session, "after_commit")
def _flush(session: Session) -> None:
    if session.info.get("savepoints"):
        return
    for target, body in session.info.pop("outbox", []):
        try:
            client.publish(target, body)
        except redis.RedisError:
            # Clients refresh by polling as well; a lost push must not fail a committed change.
            log.warning("realtime publish failed", exc_info=True)


@event.listens_for(Session, "after_rollback")
def _discard(session: Session) -> None:
    kept = session.info["savepoints"][-1] if session.info.get("savepoints") else 0
    del session.info.get("outbox", [])[kept:]


def rate_limit(key: str, allowed: int, seconds: int) -> None:
    """Fixed-window limit. Fails closed: without Redis, logins are refused rather than unlimited."""
    window = f"pf:rate:{key}:{int(time.time()) // seconds}"
    try:
        with client.pipeline() as pipe:
            pipe.incr(window)
            pipe.expire(window, seconds)
            count = pipe.execute()[0]
    except redis.RedisError:
        raise ApiError(503, "engine_unavailable") from None
    if count > allowed:
        raise ApiError(429, "too_many_requests")

"""Redis: rate limiting and the event queue. Without BP_REDIS_URL (tests, single process) an in-process fallback is used."""
import time
from collections import defaultdict
from functools import lru_cache

from .config import settings
from .db import dumps, transaction
from .errors import DomainError

STREAM = "bankpolski.events"
_local: dict[str, list[float]] = defaultdict(list)


@lru_cache
def redis_client():
    if not settings().redis_url:
        return None
    import redis
    return redis.Redis.from_url(settings().redis_url, socket_timeout=2)


def rate_limit(bucket: str, limit: int, seconds: int):
    r = redis_client()
    if r is not None:
        key = f"rl:{bucket}:{int(time.time()) // seconds}"
        n = r.incr(key)
        r.expire(key, seconds)
    else:
        now = time.time()
        _local[bucket] = [t for t in _local[bucket] if t > now - seconds] + [now]
        n = len(_local[bucket])
    if n > limit:
        raise DomainError("TOO_MANY_REQUESTS")


def relay_outbox(batch: int = 500) -> int:
    """Move committed events to the Redis stream. At-least-once: consumers deduplicate on `id`."""
    r = redis_client()
    with transaction() as db:
        rows = db.all("SELECT id, topic, key, payload, created_at FROM audit.outbox WHERE published_at IS NULL ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED", (batch,))
        if r is not None:
            pipe = r.pipeline()
            for e in rows:
                pipe.xadd(STREAM, {"id": e["id"], "topic": e["topic"], "key": e["key"] or "", "payload": dumps(e["payload"]), "at": e["created_at"].isoformat()},
                          maxlen=1_000_000, approximate=True)
            pipe.execute()
        if rows:
            db.exec("UPDATE audit.outbox SET published_at=now() WHERE id = ANY(%s)", ([e["id"] for e in rows],))
        return len(rows)

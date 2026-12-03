from datetime import UTC, datetime, timedelta, timezone

from nexus.platform.audit.models import AuditEvent
from nexus.platform.audit.service import GENESIS_HASH, compute_hash


def _event(**kw):
    base = dict(id=1, occurred_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC), actor_user_id=None, actor_username="system",
                session_id=None, action="x.created", resource_type="x", resource_id="1", resource_ref="X-1",
                outcome="SUCCESS", ip=None, request_id=None, details={"a": 1, "b": [1, 2]}, prev_hash=GENESIS_HASH)
    return AuditEvent(**(base | kw))


def test_hash_is_deterministic_and_content_sensitive():
    h = compute_hash(_event())
    assert h == compute_hash(_event())
    assert h != compute_hash(_event(outcome="DENIED"))
    assert h != compute_hash(_event(details={"a": 2, "b": [1, 2]}))
    assert h != compute_hash(_event(prev_hash="f" * 64))
    assert h != compute_hash(_event(id=2))


def test_hash_independent_of_timezone_representation_and_key_order():
    london = timezone(timedelta(hours=1))
    same_instant = datetime(2026, 12, 3, 13, 0, tzinfo=london)
    assert compute_hash(_event()) == compute_hash(_event(occurred_at=same_instant))
    assert compute_hash(_event()) == compute_hash(_event(details={"b": [1, 2], "a": 1}))

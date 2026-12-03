"""Global search across modules.

Business modules register providers; each provider applies its own permission and ABAC filtering, so search
never reveals a record the caller could not open directly.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass

from sqlalchemy.orm import Session

from nexus.core.context import Actor


@dataclass(frozen=True)
class SearchHit:
    kind: str  # client | transaction | approval | user
    id: str
    reference: str
    title: str
    subtitle: str
    link: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


Provider = Callable[[Session, Actor, str, int], list[SearchHit]]
_providers: dict[str, tuple[str | None, Provider]] = {}


def register(kind: str, provider: Provider, *, permission: str | None) -> None:
    _providers[kind] = (permission, provider)


def search(db: Session, actor: Actor, q: str, limit_per_kind: int = 6) -> dict[str, list[SearchHit]]:
    q = q.strip()
    if len(q) < 2:
        return {}
    results: dict[str, list[SearchHit]] = {}
    for kind, (permission, provider) in _providers.items():
        if permission and not actor.has(permission):
            continue
        hits = provider(db, actor, q, limit_per_kind)
        if hits:
            results[kind] = hits
    return results


def like_pattern(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"

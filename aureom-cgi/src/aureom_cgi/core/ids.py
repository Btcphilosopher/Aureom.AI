"""Stable entity identifiers.

Every entity carries an identifier that is independent of its display name.
Identifiers have the form ``<prefix>_<16 lowercase hex digits>`` where the
prefix names the entity kind. Renaming never changes an identifier; duplicating
always allocates new identifiers; saving and loading preserve them exactly.

Stdlib only (shared with the Blender worker).
"""
from __future__ import annotations

import hashlib
import re
import secrets

PREFIXES = {
    "object": "ob",
    "collection": "co",
    "material": "ma",
    "asset": "as",
    "track": "tr",
    "modifier": "md",
    "viewpoint": "vp",
    "generator": "pg",
    "mesh": "me",
    "job": "jb",
    "project": "pr",
    "request": "rq",
}
KINDS_BY_PREFIX = {v: k for k, v in PREFIXES.items()}
_ID_RE = re.compile(r"^([a-z]{2})_([0-9a-f]{16})$")


class IdFactory:
    """Allocates identifiers. Seeded factories are deterministic (used by
    tests, the reproducible demo and procedural generators)."""

    def __init__(self, seed: str | None = None):
        self._seed = seed
        self._counter = 0

    def new(self, kind: str) -> str:
        prefix = PREFIXES[kind]
        if self._seed is None:
            return f"{prefix}_{secrets.token_hex(8)}"
        self._counter += 1
        digest = hashlib.sha256(f"{self._seed}:{kind}:{self._counter}".encode()).hexdigest()
        return f"{prefix}_{digest[:16]}"


_default_factory = IdFactory()


def new_id(kind: str) -> str:
    return _default_factory.new(kind)


def derived_id(kind: str, *parts: object) -> str:
    """Deterministic identifier derived from other values (e.g. a procedural
    generator id and an item index) so that regeneration is reproducible."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return f"{PREFIXES[kind]}_{digest[:16]}"


def is_valid_id(value: object, kind: str | None = None) -> bool:
    if not isinstance(value, str):
        return False
    m = _ID_RE.match(value)
    if not m:
        return False
    if kind is not None:
        return m.group(1) == PREFIXES[kind]
    return m.group(1) in KINDS_BY_PREFIX


def id_kind(value: str) -> str | None:
    m = _ID_RE.match(value or "")
    return KINDS_BY_PREFIX.get(m.group(1)) if m else None


def content_id(kind: str, payload: bytes) -> str:
    """Content-addressed identifier (immutable mesh blobs)."""
    return f"{PREFIXES[kind]}_{hashlib.sha256(payload).hexdigest()[:16]}"

"""Identifiers and time helpers."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone

from .hashing import sha256_text


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utcnow().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    """Time-ordered unique id: prefix, millisecond time and randomness (sortable like a ULID)."""
    millis = int(time.time() * 1000)
    return f"{prefix}_{millis:013x}{os.urandom(5).hex()}"


def dataset_id_for(source_name: str, uri: str) -> str:
    """A dataset is one logical source location; every content change becomes a new version of it."""
    return "ds_" + sha256_text(f"{source_name}\x00{uri}")[:16]


def version_id_for(dataset_id: str, content_sha256: str) -> str:
    return "dv_" + sha256_text(f"{dataset_id}\x00{content_sha256}")[:16]


def deterministic_uuid(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "genii-continual:" + ":".join(parts)))

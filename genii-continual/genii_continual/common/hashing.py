"""Stable hashing used for identifiers, deduplication, splits and provenance."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np


def _default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        f = float(value)
        return None if math.isnan(f) else f
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return hashlib.sha256(bytes(value)).hexdigest()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, set):
        return sorted(value, key=str)
    return str(value)


def canonical_json(value: Any) -> str:
    """JSON with sorted keys and no whitespace: equal values always give equal text."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_default, ensure_ascii=False, allow_nan=False)


def _finite(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


def storage_json(value: Any) -> str:
    """JSON for database columns: datetimes, numpy values and paths are converted and non-finite floats
    become null, so the text is valid on every backend (PostgreSQL rejects NaN in JSON)."""
    return json.dumps(_finite(json.loads(json.dumps(value, default=_default))), ensure_ascii=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_text(canonical_json(value))


def sha256_file(path: str | Path, block: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(block):
            digest.update(chunk)
    return digest.hexdigest()


def normalise_cell(value: Any) -> Any:
    """Canonical form of one table cell so that the same row always hashes the same way."""
    if value is None:
        return None
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if value.is_integer() and abs(value) < 2**53:
            return int(value)
        return round(value, 12)
    if isinstance(value, (np.floating,)):
        return normalise_cell(float(value))
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return sha256_bytes(bytes(value))
    if isinstance(value, (list, tuple, np.ndarray)):
        return [normalise_cell(v) for v in list(value)]
    if isinstance(value, dict):
        return {str(k): normalise_cell(v) for k, v in value.items()}
    return value


def record_hash(row: dict[str, Any], ignore: tuple[str, ...] = ()) -> str:
    """Content hash of a record, independent of column order. Keys starting with '_' are bookkeeping and ignored."""
    clean = {k: normalise_cell(v) for k, v in row.items() if not k.startswith("_") and k not in ignore}
    return sha256_json(clean)[:24]


def split_bucket(record_id: str, buckets: int = 10_000) -> int:
    """Deterministic bucket of a record id; a record keeps its bucket (and so its split) forever."""
    return int(hashlib.blake2b(record_id.encode("ascii"), digest_size=8).hexdigest(), 16) % buckets


def is_holdout(record_id: str, fraction: float) -> bool:
    return split_bucket(record_id) < int(round(fraction * 10_000))


def stable_seed(*parts: Any) -> int:
    return int(sha256_json(list(parts))[:8], 16)

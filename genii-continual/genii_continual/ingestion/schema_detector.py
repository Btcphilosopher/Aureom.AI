"""Schema detection: physical types from Arrow, semantic types and roles from the values themselves."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ..common.hashing import sha256_json

UNIT_VALUE_RE = re.compile(r"^\s*([-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)\s*([A-Za-z°µ/%][A-Za-z0-9°µ/^·*%\-]*)\s*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?")
ID_NAME_RE = re.compile(r"(^id$|_id$|^id_|identifier|uuid|^key$|code$)", re.IGNORECASE)
TIME_NAME_RE = re.compile(r"(time|date|timestamp|^ts$|_at$|datetime|period)", re.IGNORECASE)
UNIT_IN_NAME_RE = re.compile(r"[_\s(\[]([a-zA-Z°µ/%]{1,8})[)\]]?$")


@dataclass
class FieldSchema:
    name: str
    physical_type: str
    semantic_type: str  # integer | float | boolean | datetime | categorical | text | identifier | quantity | vector | json | binary
    role: str = "feature"  # identifier | timestamp | text | feature | target | metadata
    nullable: bool = True
    null_fraction: float = 0.0
    n_unique: int = 0
    unit: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    examples: list[Any] = field(default_factory=list)


@dataclass
class DatasetSchema:
    fields: list[FieldSchema]
    n_rows: int
    text_column: str | None = None
    timestamp_column: str | None = None
    id_column: str | None = None

    def fingerprint(self) -> str:
        return sha256_json([(f.name, f.semantic_type) for f in self.fields])[:16]

    def field(self, name: str) -> FieldSchema | None:
        return next((f for f in self.fields if f.name == name), None)

    def numeric_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.semantic_type in {"integer", "float", "quantity"}
                and f.role not in {"identifier"}]

    def categorical_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.semantic_type in {"categorical", "boolean"}]

    def to_dict(self) -> dict[str, Any]:
        return {"fields": [asdict(f) for f in self.fields], "n_rows": self.n_rows, "text_column": self.text_column,
                "timestamp_column": self.timestamp_column, "id_column": self.id_column,
                "fingerprint": self.fingerprint()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DatasetSchema:
        return cls(fields=[FieldSchema(**f) for f in data.get("fields", [])], n_rows=data.get("n_rows", 0),
                   text_column=data.get("text_column"), timestamp_column=data.get("timestamp_column"),
                   id_column=data.get("id_column"))


def _sample(col: pa.ChunkedArray, n: int = 2000) -> list[Any]:
    values = col.drop_null() if hasattr(col, "drop_null") else col
    if len(values) > n:
        idx = np.linspace(0, len(values) - 1, n).astype(int)
        values = values.take(pa.array(idx))
    return values.to_pylist()


def _numeric_stats(col: pa.ChunkedArray) -> dict[str, Any]:
    arr = np.asarray(pc.cast(col.drop_null(), pa.float64()).to_numpy(zero_copy_only=False), dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {}
    return {"min": float(arr.min()), "max": float(arr.max()), "mean": float(arr.mean()),
            "std": float(arr.std(ddof=1)) if arr.size > 1 else 0.0, "median": float(np.median(arr)),
            "monotonic_increasing": bool(np.all(np.diff(arr) >= 0)) if arr.size > 1 else False}


def detect_field(name: str, col: pa.ChunkedArray, n_rows: int) -> FieldSchema:
    t = col.type
    nulls = col.null_count
    sample = _sample(col)
    try:
        n_unique = len(pc.unique(col.drop_null())) if not pa.types.is_list(t) else len(sample)
    except (pa.ArrowNotImplementedError, pa.ArrowInvalid):
        n_unique = len({str(v) for v in sample})
    fs = FieldSchema(name=name, physical_type=str(t), semantic_type="binary", nullable=nulls > 0,
                     null_fraction=nulls / n_rows if n_rows else 0.0, n_unique=n_unique,
                     examples=[v if not isinstance(v, (bytes, list)) else str(v)[:60] for v in sample[:3]])
    unique_ratio = n_unique / max(1, n_rows - nulls)

    if pa.types.is_boolean(t):
        fs.semantic_type = "boolean"
    elif pa.types.is_integer(t):
        fs.semantic_type = "integer"
        fs.stats = _numeric_stats(col)
        if ID_NAME_RE.search(name) and unique_ratio > 0.95:
            fs.semantic_type, fs.role = "identifier", "identifier"
        elif n_unique <= 12 and n_rows >= 50 and not TIME_NAME_RE.search(name):
            fs.stats["low_cardinality"] = True
    elif pa.types.is_floating(t) or pa.types.is_decimal(t):
        fs.semantic_type = "float"
        fs.stats = _numeric_stats(col)
    elif pa.types.is_temporal(t):
        fs.semantic_type, fs.role = "datetime", "timestamp"
        if sample:
            fs.stats = {"min": str(min(sample)), "max": str(max(sample))}
    elif pa.types.is_list(t) or pa.types.is_fixed_size_list(t):
        fs.semantic_type = "vector"
        lengths = {len(v) for v in sample if v is not None}
        fs.stats = {"dims": sorted(lengths)[:5]}
    elif pa.types.is_string(t) or pa.types.is_large_string(t):
        strings = [s for s in sample if isinstance(s, str)]
        lengths = np.array([len(s) for s in strings]) if strings else np.array([0])
        fs.stats = {"mean_length": float(lengths.mean()), "max_length": int(lengths.max())}
        unit_hits = [UNIT_VALUE_RE.match(s) for s in strings]
        if strings and sum(m is not None for m in unit_hits) / len(strings) > 0.9:
            units = [m.group(2) for m in unit_hits if m]
            fs.semantic_type = "quantity"
            fs.unit = max(set(units), key=units.count)
            fs.stats["units"] = sorted(set(units))[:10]
        elif strings and sum(bool(DATE_RE.match(s)) for s in strings) / len(strings) > 0.9:
            fs.semantic_type, fs.role = "datetime", "timestamp"
        elif strings and all(s[:1] in "{[" for s in strings[:50]) and fs.stats["mean_length"] > 2:
            fs.semantic_type = "json"
        elif fs.stats["mean_length"] > 60 or (fs.stats["mean_length"] > 25 and unique_ratio > 0.9 and
                                              np.mean([s.count(" ") for s in strings]) >= 3):
            fs.semantic_type, fs.role = "text", "text"
        elif ID_NAME_RE.search(name) and unique_ratio > 0.95:
            fs.semantic_type, fs.role = "identifier", "identifier"
        elif unique_ratio <= 0.5 or n_unique <= 50:
            fs.semantic_type = "categorical"
            counts: dict[str, int] = {}
            for s in strings:
                counts[s] = counts.get(s, 0) + 1
            fs.stats["top"] = sorted(counts.items(), key=lambda kv: -kv[1])[:8]
        elif unique_ratio > 0.95 and fs.stats["mean_length"] < 40:
            fs.semantic_type, fs.role = "identifier", "identifier"
        else:
            fs.semantic_type = "text" if fs.stats["mean_length"] > 15 else "categorical"
            fs.role = "text" if fs.semantic_type == "text" else "feature"
    if fs.semantic_type in {"integer", "float"} and fs.unit is None:
        match = UNIT_IN_NAME_RE.search(name)
        if match and match.group(1).lower() not in {"id", "no", "num", "idx"}:
            suffix = match.group(1)
            base = name[:match.start()].lower()
            # single-letter temperature suffixes are only units on temperature-like columns (temp_c, melting_point_k)
            if suffix.lower() in {"c", "k", "f"} and re.search(r"temp|point|melt|boil|freez", base):
                fs.unit = {"c": "°C", "k": "K", "f": "°F"}[suffix.lower()]
            elif len(suffix) > 1 or suffix in {"m", "g", "s", "A", "V", "W", "J", "N", "K", "L"}:
                fs.unit = suffix
    if TIME_NAME_RE.search(name) and fs.semantic_type in {"integer", "float", "datetime"} and fs.role == "feature":
        fs.role = "timestamp"
    if name.startswith("_"):
        fs.role = "metadata"
    return fs


def detect_schema(table: pa.Table, text_column: str | None = None) -> DatasetSchema:
    n = table.num_rows
    fields = [detect_field(name, table.column(name), n) for name in table.column_names]
    if text_column is None:
        texts = [f for f in fields if f.semantic_type == "text" and not f.name.startswith("_")]
        if texts:
            text_column = max(texts, key=lambda f: f.stats.get("mean_length", 0)).name
    timestamp = next((f.name for f in fields if f.role == "timestamp"), None)
    ident = next((f.name for f in fields if f.role == "identifier" and not f.name.startswith("_")), None)
    if text_column:
        f = next(f for f in fields if f.name == text_column)
        f.semantic_type, f.role = "text", "text"
    return DatasetSchema(fields=fields, n_rows=n, text_column=text_column, timestamp_column=timestamp, id_column=ident)


def schema_drift(previous: DatasetSchema | None, current: DatasetSchema) -> dict[str, Any]:
    if previous is None:
        return {"first_version": True}
    before = {f.name: f.semantic_type for f in previous.fields if not f.name.startswith("_")}
    after = {f.name: f.semantic_type for f in current.fields if not f.name.startswith("_")}
    changed = {k: {"from": before[k], "to": after[k]} for k in before.keys() & after.keys() if before[k] != after[k]}
    return {"added": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys()),
            "type_changes": changed, "compatible": not changed and not (before.keys() - after.keys())}

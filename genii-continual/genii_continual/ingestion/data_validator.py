"""Data validation: missing values, duplicates and near-duplicates, type and plausibility violations, outliers,
schema drift, and a statistical quality profile from the stats engine (R when installed)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ..common import native, units
from ..common.text import normalise_unicode
from .schema_detector import UNIT_VALUE_RE, DatasetSchema, schema_drift


@dataclass
class ValidationReport:
    status: str = "pass"  # pass | warn | fail
    n_rows: int = 0
    missing: dict[str, float] = field(default_factory=dict)
    missing_alerts: list[str] = field(default_factory=list)
    rows_with_missing: int = 0
    missing_patterns: list[dict[str, Any]] = field(default_factory=list)
    co_missing: list[tuple[str, str, float]] = field(default_factory=list)
    exact_duplicates: int = 0
    near_duplicate_groups: list[list[str]] = field(default_factory=list)
    type_violations: dict[str, int] = field(default_factory=dict)
    plausibility_violations: dict[str, int] = field(default_factory=dict)
    outliers: dict[str, int] = field(default_factory=dict)
    schema_drift: dict[str, Any] = field(default_factory=dict)
    quality_profile: dict[str, Any] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["near_duplicate_groups"] = self.near_duplicate_groups[:200]
        out["n_near_duplicate_groups"] = len(self.near_duplicate_groups)
        return out


# ------------------------------------------------------------------------------------------------ near duplicates

def _normalise_for_minhash(text: str) -> str:
    return " ".join(normalise_unicode(text).lower().split())


def near_duplicate_groups(texts: list[str], ids: list[str], threshold: float = 0.8, num_perm: int = 128,
                          bands: int | None = None) -> list[list[str]]:
    """Groups of record ids whose texts have MinHash-estimated Jaccard similarity >= threshold.

    LSH banding finds candidate pairs in near-linear time; each candidate is then checked against the threshold,
    and accepted pairs are joined with union-find.
    """
    if len(texts) < 2:
        return []
    sigs = native.minhash_signatures([_normalise_for_minhash(t) for t in texts], num_perm=num_perm)
    if bands is None:  # choose b, r with (1/b)^(1/r) close to the threshold
        best = min(((b, num_perm // b) for b in range(1, num_perm + 1) if num_perm % b == 0),
                   key=lambda br: abs((1.0 / br[0]) ** (1.0 / br[1]) - threshold * 0.9))
        bands = best[0]
    rows = num_perm // bands
    parent = list(range(len(texts)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    checked: set[tuple[int, int]] = set()
    for b in range(bands):
        buckets: dict[bytes, list[int]] = {}
        block = np.ascontiguousarray(sigs[:, b * rows:(b + 1) * rows])
        for i in range(len(texts)):
            buckets.setdefault(block[i].tobytes(), []).append(i)
        for members in buckets.values():
            if len(members) < 2 or len(members) > 500:
                continue
            for x in range(len(members)):
                for y in range(x + 1, len(members)):
                    i, j = members[x], members[y]
                    if (i, j) in checked:
                        continue
                    checked.add((i, j))
                    if float(np.mean(sigs[i] == sigs[j])) >= threshold:
                        ri, rj = find(i), find(j)
                        if ri != rj:
                            parent[rj] = ri
    groups: dict[int, list[str]] = {}
    for i in range(len(texts)):
        groups.setdefault(find(i), []).append(ids[i])
    return [g for g in groups.values() if len(g) > 1]


# ------------------------------------------------------------------------------------------------ validation

def _column_values(table: pa.Table, name: str) -> np.ndarray:
    col = table.column(name)
    try:
        return np.asarray(pc.cast(col, pa.float64()).to_numpy(zero_copy_only=False), dtype=float)
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
        return np.full(len(col), np.nan)


def validate(table: pa.Table, schema: DatasetSchema, previous_schema: DatasetSchema | None = None,
             near_duplicate_threshold: float = 0.8, missing_alert: float = 0.3, num_perm: int = 128,
             stats_engine: Any = None) -> ValidationReport:
    report = ValidationReport(n_rows=table.num_rows)
    if table.num_rows == 0:
        report.status = "fail"
        report.issues.append("no records")
        return report
    data_columns = [c for c in table.column_names if not c.startswith("_")]

    # Missing values
    null_matrix = np.zeros((table.num_rows, len(data_columns)), dtype=bool)
    for j, name in enumerate(data_columns):
        col = table.column(name)
        mask = np.asarray(col.is_null().to_numpy(zero_copy_only=False), dtype=bool)
        if pa.types.is_string(col.type):
            values = col.to_pylist()
            mask |= np.array([isinstance(v, str) and not v.strip() for v in values], dtype=bool)
        elif pa.types.is_floating(col.type):
            mask |= np.isnan(_column_values(table, name))
        null_matrix[:, j] = mask
        frac = float(mask.mean())
        report.missing[name] = round(frac, 6)
        if frac > missing_alert:
            report.missing_alerts.append(name)
    report.rows_with_missing = int(null_matrix.any(axis=1).sum())
    if report.rows_with_missing:
        patterns: dict[tuple[str, ...], int] = {}
        for row in null_matrix[null_matrix.any(axis=1)]:
            key = tuple(data_columns[j] for j in np.flatnonzero(row))
            patterns[key] = patterns.get(key, 0) + 1
        report.missing_patterns = [{"columns": list(k), "rows": v}
                                   for k, v in sorted(patterns.items(), key=lambda kv: -kv[1])[:5]]
        varying = [j for j in range(len(data_columns)) if 0 < null_matrix[:, j].mean() < 1]
        for a in range(len(varying)):
            for b in range(a + 1, len(varying)):
                x, y = null_matrix[:, varying[a]], null_matrix[:, varying[b]]
                if x.std() > 0 and y.std() > 0:
                    r = float(np.corrcoef(x, y)[0, 1])
                    if r > 0.8:
                        report.co_missing.append((data_columns[varying[a]], data_columns[varying[b]], round(r, 3)))

    # Duplicates
    if "_record_id" in table.column_names:
        ids = table.column("_record_id").to_pylist()
        report.exact_duplicates = len(ids) - len(set(ids))
        if schema.text_column and schema.text_column in table.column_names:
            texts = [t or "" for t in table.column(schema.text_column).to_pylist()]
            report.near_duplicate_groups = near_duplicate_groups(texts, ids, near_duplicate_threshold, num_perm)

    # Types, plausibility and outliers
    numeric_for_profile: dict[str, list[float]] = {}
    for f in schema.fields:
        if f.name.startswith("_") or f.name not in table.column_names:
            continue
        col = table.column(f.name)
        if f.semantic_type == "quantity":
            values = [v for v in col.to_pylist() if isinstance(v, str) and v.strip()]
            bad = 0
            implausible = 0
            parsed = []
            for v in values:
                m = UNIT_VALUE_RE.match(v)
                if not m:
                    bad += 1
                    continue
                number = float(m.group(1).replace(",", "."))
                parsed.append(number)
                if not units.plausible(number, m.group(2)):
                    implausible += 1
            if bad:
                report.type_violations[f.name] = bad
            if implausible:
                report.plausibility_violations[f.name] = implausible
            numeric_for_profile[f.name] = parsed[:5000]
        elif f.semantic_type in {"integer", "float"}:
            values = _column_values(table, f.name)
            finite = values[np.isfinite(values)]
            if f.unit and finite.size:
                implausible = int(sum(not units.plausible(float(v), f.unit) for v in finite))
                if implausible:
                    report.plausibility_violations[f.name] = implausible
            if finite.size >= 8:
                median = np.median(finite)
                mad = np.median(np.abs(finite - median)) * 1.4826
                if mad > 0:
                    n_out = int(np.sum(np.abs(finite - median) / mad > 6))
                    if n_out:
                        report.outliers[f.name] = n_out
                numeric_for_profile[f.name] = finite[: 5000].tolist()
        elif f.semantic_type == "categorical" and pa.types.is_string(col.type):
            continue

    report.schema_drift = schema_drift(previous_schema, schema)
    if stats_engine is not None and numeric_for_profile:
        try:
            report.quality_profile = stats_engine.run("data_quality", {"columns": numeric_for_profile})
        except Exception as exc:  # noqa: BLE001 - the profile is informative, not required
            report.quality_profile = {"error": str(exc)}

    if report.missing_alerts:
        report.issues.append(f"columns missing more than {missing_alert:.0%}: {', '.join(report.missing_alerts)}")
    if report.exact_duplicates:
        report.issues.append(f"{report.exact_duplicates} exact duplicate records")
    if report.near_duplicate_groups:
        report.issues.append(f"{len(report.near_duplicate_groups)} groups of near-duplicate texts")
    if report.type_violations:
        report.issues.append(f"type violations: {report.type_violations}")
    if report.plausibility_violations:
        report.issues.append(f"physically implausible values: {report.plausibility_violations}")
    if report.schema_drift.get("compatible") is False:
        report.issues.append(f"schema changed incompatibly: {report.schema_drift}")
    if report.issues:
        report.status = "warn"
    if report.type_violations and sum(report.type_violations.values()) > 0.5 * table.num_rows:
        report.status = "fail"
    return report

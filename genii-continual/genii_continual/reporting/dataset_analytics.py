"""Dataset analytics: inventory, per-cycle changes (new datasets, new versions, schema changes, quality) and the
storage picture (logical bytes, archived bytes, selected compressed representations)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from ..infrastructure.database import (
    CompressionResultRow,
    Database,
    DatasetRow,
    DatasetVersionRow,
    RecordRow,
)


def _columns(schema: dict[str, Any]) -> dict[str, str]:
    return {f["name"]: f.get("semantic_type", "?") for f in schema.get("fields", []) if not f["name"].startswith("_")}


def schema_diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    a, b = _columns(old), _columns(new)
    return {"added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "retyped": sorted(c for c in set(a) & set(b) if a[c] != b[c])}


def inventory(db: Database) -> list[dict[str, Any]]:
    out = []
    with db.session() as s:
        for d in s.execute(select(DatasetRow).order_by(DatasetRow.created_at)).scalars():
            v = s.get(DatasetVersionRow, d.current_version_id) if d.current_version_id else None
            out.append({"id": d.id, "name": d.name, "domain": d.domain, "modality": d.modality, "source": d.source_name,
                        "uri": d.uri, "version": v.number if v else None, "records": v.n_records if v else 0,
                        "bytes": v.size_bytes if v else 0, "status": v.status if v else None,
                        "validation": (v.validation_json or {}).get("status") if v else None})
    return out


def totals(db: Database) -> dict[str, Any]:
    with db.session() as s:
        current = [s.get(DatasetVersionRow, vid) for (vid,) in s.execute(
            select(DatasetRow.current_version_id).where(DatasetRow.current_version_id.is_not(None)))]
        current = [v for v in current if v is not None]
        logical = sum(v.size_bytes for v in current)
        selected = 0
        best_lossless = 0
        for v in current:
            rows = list(s.execute(select(CompressionResultRow).where(CompressionResultRow.version_id == v.id)).scalars())
            sel = [r for r in rows if (r.details_json or {}).get("selected")]
            lossless = [r.compressed_bytes for r in rows if r.lossless and r.compressed_bytes]
            best_lossless += min(lossless) if lossless else v.size_bytes
            selected += sel[0].compressed_bytes if sel else (min(lossless) if lossless else v.size_bytes)
        records = int(s.execute(select(func.count()).select_from(RecordRow).where(RecordRow.removed.is_(False))).scalar() or 0)
        processed = int(s.execute(select(func.coalesce(func.sum(DatasetVersionRow.n_records), 0))).scalar() or 0)
        versions = int(s.execute(select(func.count()).select_from(DatasetVersionRow)).scalar() or 0)
    return {"datasets": len(current), "versions": versions, "records_current": records,
            "records_processed": processed, "dataset_bytes": logical, "lossless_bytes": best_lossless,
            "selected_representation_bytes": selected,
            "lossless_ratio": logical / best_lossless if best_lossless else None,
            "representation_ratio": logical / selected if selected else None}


def changes(db: Database, cycle_id: str) -> dict[str, Any]:
    """Dataset changes in one cycle: new datasets, new versions of known datasets, schema changes, record churn and
    validation findings."""
    new_datasets, new_versions = [], []
    with db.session() as s:
        versions = list(s.execute(select(DatasetVersionRow).where(DatasetVersionRow.cycle_id == cycle_id)).scalars())
        for v in versions:
            d = s.get(DatasetRow, v.dataset_id)
            validation = v.validation_json or {}
            entry = {"dataset_id": v.dataset_id, "name": d.name if d else v.dataset_id, "version": v.number,
                     "version_id": v.id, "records": v.n_records, "new_records": v.n_new_records,
                     "removed_records": v.n_removed_records, "bytes": v.size_bytes,
                     "modality": d.modality if d else None, "domain": d.domain if d else None,
                     "validation": validation.get("status"),
                     "issues": [str(i) for i in validation.get("issues", [])][:8],
                     "exact_duplicates": validation.get("exact_duplicates", 0),
                     "near_duplicate_groups": validation.get("n_near_duplicate_groups", 0),
                     "missing_alerts": validation.get("missing_alerts", [])[:8],
                     "sha256": v.content_sha256}
            if v.parent_version_id:
                parent = s.get(DatasetVersionRow, v.parent_version_id)
                entry["schema_changes"] = schema_diff(parent.schema_json if parent else {}, v.schema_json)
                new_versions.append(entry)
            else:
                new_datasets.append(entry)
    return {"new_datasets": new_datasets, "new_versions": new_versions,
            "records_added": sum(e["new_records"] for e in new_datasets + new_versions),
            "records_removed": sum(e["removed_records"] for e in new_versions),
            "bytes_ingested": sum(e["bytes"] for e in new_datasets + new_versions)}


def compression_by_method(db: Database, cycle_id: str | None = None) -> list[dict[str, Any]]:
    with db.session() as s:
        q = select(CompressionResultRow.method, func.count(), func.sum(CompressionResultRow.original_bytes),
                   func.sum(CompressionResultRow.compressed_bytes), func.avg(CompressionResultRow.reconstruction_error),
                   func.avg(CompressionResultRow.semantic_retention), func.avg(CompressionResultRow.retrieval_accuracy),
                   func.avg(CompressionResultRow.downstream_score), func.sum(CompressionResultRow.seconds))
        if cycle_id:
            q = q.where(CompressionResultRow.cycle_id == cycle_id)
        rows = s.execute(q.group_by(CompressionResultRow.method)).all()
    out = []
    for method, n, orig, comp, rec, sem, ret, down, secs in rows:
        out.append({"method": method, "versions": n, "original_bytes": orig or 0, "compressed_bytes": comp or 0,
                    "ratio": (orig / comp) if comp else None, "reconstruction_error": rec, "semantic_retention": sem,
                    "retrieval_accuracy": ret, "downstream_score": down, "seconds": secs})
    return sorted(out, key=lambda r: -(r["ratio"] or 0))

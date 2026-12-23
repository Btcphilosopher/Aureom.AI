"""Source attribution: where each dataset version came from, and the chain back to the original bytes."""

from __future__ import annotations

import platform
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select

from ..infrastructure.database import Database, DatasetRow, DatasetVersionRow, RecordRow


@dataclass
class Provenance:
    source_name: str
    source_kind: str
    uri: str
    part: str
    sha256: str
    size_bytes: int
    fetched_at: str
    loader: str
    loader_version: str
    file_modified_at: str | None = None
    host: str = field(default_factory=platform.node)
    config_hash: str = ""
    parent_version_id: str | None = None
    archive_manifest_key: str | None = None
    native_backend: str = "python"
    stream_offset: dict[str, Any] | None = None
    member_files: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def version_lineage(db: Database, version_id: str) -> list[dict[str, Any]]:
    """Every version from this one back to the first, newest first."""
    chain: list[dict[str, Any]] = []
    with db.session() as s:
        current = s.get(DatasetVersionRow, version_id)
        while current is not None:
            chain.append({"version_id": current.id, "number": current.number, "sha256": current.content_sha256,
                          "created_at": current.created_at.isoformat(), "provenance": current.provenance_json,
                          "n_records": current.n_records, "n_new_records": current.n_new_records})
            current = s.get(DatasetVersionRow, current.parent_version_id) if current.parent_version_id else None
    return chain


def record_lineage(db: Database, record_id: str) -> dict[str, Any] | None:
    """Trace one record to its dataset, the version that introduced it and the archived source bytes."""
    with db.session() as s:
        record = s.get(RecordRow, record_id)
        if record is None:
            return None
        dataset = s.get(DatasetRow, record.dataset_id)
        first = s.get(DatasetVersionRow, record.first_version_id)
        return {
            "record_id": record.id, "split": record.split, "origin": record.origin, "removed": record.removed,
            "dataset": {"id": dataset.id, "name": dataset.name, "uri": dataset.uri, "source": dataset.source_name}
            if dataset else None,
            "introduced_in": {"version_id": first.id, "number": first.number,
                              "archive_manifest_key": first.archive_manifest_key,
                              "provenance": first.provenance_json} if first else None,
            "last_seen_version": record.last_version_id,
        }


def dataset_versions(db: Database, dataset_id: str) -> list[DatasetVersionRow]:
    with db.session() as s:
        return list(s.execute(select(DatasetVersionRow).where(DatasetVersionRow.dataset_id == dataset_id)
                              .order_by(DatasetVersionRow.number)).scalars())

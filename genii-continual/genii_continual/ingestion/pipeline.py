"""The ingestion engine: scan sources, detect what is new, load, identify records, split, validate, archive and
version.

* Every dataset is one source location (a file, a sheet or table inside a file, a media folder, a stream) with a
  stable id; every content change becomes a new numbered version with its parent recorded.
* Every record gets an id from its content. Its split (train or evaluation holdout) is a pure function of the content,
  so identical content in two datasets always lands in the same split and evaluation data can never leak into
  training through a copy.
* Only records not seen in earlier versions are marked new; later stages work incrementally on them.
* Original bytes go into the immutable raw archive before anything else happens to them.
"""

from __future__ import annotations

import io
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import insert, select, update

from ..common import native
from ..common.config import Settings, SourceConfig
from ..common.hashing import is_holdout, record_hash, sha256_text
from ..common.ids import dataset_id_for, iso_now, utcnow, version_id_for
from ..common.logging import get_logger
from ..infrastructure.database import (
    Database,
    DatasetRow,
    DatasetVersionRow,
    RecordRow,
    StreamOffsetRow,
)
from ..infrastructure.object_store import ObjectStore
from ..memory.raw_memory import RawArchive
from .data_loader import (
    GROUP_LOADERS,
    LOADER_VERSION,
    SUPPORTED_KINDS,
    LoadedData,
    load_file,
    load_group,
)
from .data_validator import validate
from .provenance import Provenance
from .schema_detector import DatasetSchema, detect_schema
from .streaming_ingestion import make_stream

log = get_logger("ingestion")
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".ipynb_checkpoints"}


@dataclass
class IngestedVersion:
    """A dataset version as later stages see it. The table is loaded from the object store on first use."""

    dataset_id: str
    version_id: str
    number: int
    name: str
    uri: str
    domain: str
    modality: str
    schema: DatasetSchema
    table_key: str
    n_records: int
    n_new_records: int
    store: ObjectStore
    validation_status: str = "pass"
    metadata: dict[str, Any] = field(default_factory=dict)
    _table: pa.Table | None = field(default=None, repr=False)

    def table(self) -> pa.Table:
        if self._table is None:
            self._table = pq.read_table(io.BytesIO(self.store.get(self.table_key)))
        return self._table

    def new_rows(self) -> pa.Table:
        t = self.table()
        return t.filter(t.column("_is_new")) if "_is_new" in t.column_names else t

    def split(self, name: str, only_new: bool = False) -> pa.Table:
        t = self.new_rows() if only_new else self.table()
        return t.filter(pa.compute.equal(t.column("_split"), name))

    @property
    def text_column(self) -> str | None:
        return self.schema.text_column


def record_text(row: dict[str, Any], schema: DatasetSchema, max_chars: int = 600) -> str:
    """One record as text: its text column if it has one, otherwise 'column: value' pairs in schema order.
    Used wherever records need a textual form (semantic memory, language-model training, retrieval tests)."""
    if schema.text_column and row.get(schema.text_column):
        return str(row[schema.text_column])[:max_chars]
    parts = []
    for f in schema.fields:
        if f.name.startswith("_") or f.semantic_type in {"vector", "binary"}:
            continue
        value = row.get(f.name)
        if value is None or (isinstance(value, float) and value != value):
            continue
        if isinstance(value, float):
            value = f"{value:.6g}"
        parts.append(f"{f.name.replace('_', ' ')}: {value}")
    return "; ".join(parts)[:max_chars]


def record_texts(version: IngestedVersion, table: pa.Table | None = None) -> list[tuple[str, str, str]]:
    """(record_id, split, text) for every row of ``table`` (default: the version's new rows)."""
    table = version.new_rows() if table is None else table
    rows = table.to_pylist()
    return [(r["_record_id"], r.get("_split", "train"), record_text(r, version.schema)) for r in rows]


def version_from_row(row: DatasetVersionRow, dataset: DatasetRow, store: ObjectStore) -> IngestedVersion:
    return IngestedVersion(
        dataset_id=dataset.id, version_id=row.id, number=row.number, name=dataset.name, uri=dataset.uri,
        domain=dataset.domain, modality=dataset.modality, schema=DatasetSchema.from_dict(row.schema_json),
        table_key=row.table_key or "", n_records=row.n_records, n_new_records=row.n_new_records, store=store,
        validation_status=row.validation_json.get("status", "pass"), metadata=row.metadata_json)


def versions_for_cycle(db: Database, store: ObjectStore, cycle_id: str) -> list[IngestedVersion]:
    with db.session() as s:
        rows = list(s.execute(select(DatasetVersionRow).where(DatasetVersionRow.cycle_id == cycle_id)
                              .order_by(DatasetVersionRow.created_at)).scalars())
        datasets = {d.id: d for d in s.execute(select(DatasetRow).where(DatasetRow.id.in_(
            {r.dataset_id for r in rows}))).scalars()}
    return [version_from_row(r, datasets[r.dataset_id], store) for r in rows if r.table_key]


def current_versions(db: Database, store: ObjectStore) -> list[IngestedVersion]:
    with db.session() as s:
        datasets = list(s.execute(select(DatasetRow).where(DatasetRow.current_version_id.is_not(None))).scalars())
        rows = {r.id: r for r in s.execute(select(DatasetVersionRow).where(DatasetVersionRow.id.in_(
            [d.current_version_id for d in datasets]))).scalars()}
    return [version_from_row(rows[d.current_version_id], d, store) for d in datasets if d.current_version_id in rows]


@dataclass
class IngestionSummary:
    files_scanned: int = 0
    files_unchanged: int = 0
    versions: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    records_total: int = 0
    records_new: int = 0
    bytes_ingested: int = 0
    archive_bytes_added: int = 0
    duplicates_removed: int = 0
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


class IngestionEngine:
    def __init__(self, settings: Settings, db: Database, store: ObjectStore, stats_engine: Any = None) -> None:
        self.settings = settings
        self.cfg = settings.ingestion
        self.db = db
        self.store = store
        self.stats_engine = stats_engine
        storage = settings.storage
        self.archive = RawArchive(store, storage.archive_codec, storage.archive_level, storage.chunking.enabled,
                                  storage.chunking.min_size, storage.chunking.avg_size, storage.chunking.max_size)

    # -------------------------------------------------------------------------------------- discovery
    def discover(self, source: SourceConfig) -> list[Path]:
        root = Path(source.path or "")
        if source.kind == "file":
            return [root] if root.is_file() else []
        if not root.exists():
            return []
        workspace = self.settings.workspace_path
        pattern = root.rglob("*") if source.recursive else root.glob("*")
        files = []
        limit = self.cfg.max_file_mb * 1024 * 1024
        for p in pattern:
            if not p.is_file() or p.name.startswith(".") or any(part in SKIP_DIRS for part in p.parts):
                continue
            if workspace in p.parents and "inbox" not in p.relative_to(workspace).parts[:1]:
                continue  # never ingest the engine's own workspace (except its inbox)
            if p.stat().st_size > limit or p.stat().st_size == 0:
                continue
            files.append(p)
        return sorted(files)

    def _domain(self, source: SourceConfig, path: Path) -> str:
        if source.domain:
            return source.domain
        root = Path(source.path or path.parent)
        try:
            rel = path.relative_to(root)
            if len(rel.parts) > 1:
                return rel.parts[0].lower().replace(" ", "_")
        except ValueError:
            pass
        return path.stem.lower().split("_")[0] or "general"

    def _known_file(self, source: SourceConfig, path: Path, sha: str) -> bool:
        uri = str(path)
        with self.db.session() as s:
            datasets = list(s.execute(select(DatasetRow).where(DatasetRow.source_name == source.name,
                                                               (DatasetRow.uri == uri) | DatasetRow.uri.like(uri + "#%"))).scalars())
            if not datasets:
                return False
            versions = [s.get(DatasetVersionRow, d.current_version_id) for d in datasets if d.current_version_id]
            return bool(versions) and all(v is not None and v.provenance_json.get("sha256") == sha for v in versions)

    def pending_files(self) -> int:
        """Files in directory sources that are new or changed since their last version (a cheap size/mtime check
        against the recorded provenance; used only to plan the cycle)."""
        count = 0
        for source in self.settings.sources:
            if source.kind not in {"directory", "file"}:
                continue
            with self.db.session() as s:
                known = {d.uri: d.current_version_id for d in s.execute(
                    select(DatasetRow).where(DatasetRow.source_name == source.name)).scalars()}
                sizes = {}
                for uri, vid in known.items():
                    v = s.get(DatasetVersionRow, vid) if vid else None
                    if v is not None:
                        sizes[uri.split("#", 1)[0]] = v.provenance_json.get("size_bytes")
            for path in self.discover(source):
                if sizes.get(str(path)) != path.stat().st_size:
                    count += 1
        return count

    # -------------------------------------------------------------------------------------- run
    def run(self, cycle_id: str | None = None, sources: list[SourceConfig] | None = None) -> IngestionSummary:
        start = time.perf_counter()
        summary = IngestionSummary()
        for source in sources if sources is not None else self.settings.sources:
            try:
                if source.kind in {"directory", "file"}:
                    self._run_files(source, summary, cycle_id)
                else:
                    self._run_stream(source, summary, cycle_id)
            except Exception as exc:
                log.exception("source %s failed", source.name)
                summary.errors.append({"source": source.name, "error": str(exc)})
        summary.seconds = time.perf_counter() - start
        return summary

    def _run_files(self, source: SourceConfig, summary: IngestionSummary, cycle_id: str | None) -> None:
        paths = self.discover(source)
        scans = native.scan_files([str(p) for p in paths])
        summary.files_scanned += len(scans)
        groups: dict[tuple[str, str], list[native.FileScan]] = defaultdict(list)
        for scan in scans:
            if scan.kind in GROUP_LOADERS:
                groups[(str(Path(scan.path).parent), scan.kind)].append(scan)
                continue
            if scan.kind not in SUPPORTED_KINDS:
                summary.errors.append({"source": source.name, "file": scan.path, "error": f"unsupported kind {scan.kind}"})
                continue
            path = Path(scan.path)
            if self._known_file(source, path, scan.sha256):
                summary.files_unchanged += 1
                continue
            try:
                loaded = load_file(path, scan, self.cfg.text_chunk_chars, self.cfg.image_thumbnail)
            except Exception as exc:  # noqa: BLE001
                summary.errors.append({"source": source.name, "file": scan.path, "error": f"{type(exc).__name__}: {exc}"})
                continue
            archive = self.archive.store_file(path, {"source": source.name, "path": str(path)})
            summary.archive_bytes_added += archive.stored_bytes_added
            summary.bytes_ingested += scan.size
            for data in loaded:
                uri = f"{path}#{data.part}" if data.part else str(path)
                name = f"{path.stem}:{data.part}" if data.part else path.stem
                provenance = Provenance(
                    source_name=source.name, source_kind=source.kind, uri=uri, part=data.part, sha256=scan.sha256,
                    size_bytes=scan.size, fetched_at=iso_now(), loader=data.loader, loader_version=LOADER_VERSION,
                    file_modified_at=datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
                    config_hash=self.settings.config_hash(), archive_manifest_key=archive.manifest_key,
                    native_backend=native.BACKEND)
                content_sha = sha256_text(f"{scan.sha256}#{data.part}")
                self._commit(source, uri, name, self._domain(source, path), data, content_sha, provenance, summary,
                             cycle_id, snapshot=True)
        for (folder, kind), members in groups.items():
            members = sorted(members, key=lambda m: m.path)
            combined = sha256_text("|".join(m.sha256 for m in members))
            uri = f"{folder}#{kind}"
            dataset_id = dataset_id_for(source.name, uri)
            with self.db.session() as s:
                ds = s.get(DatasetRow, dataset_id)
                current = s.get(DatasetVersionRow, ds.current_version_id) if ds and ds.current_version_id else None
            if current is not None and current.content_sha256 == combined:
                summary.files_unchanged += len(members)
                continue
            try:
                loaded = load_group(kind, [Path(m.path) for m in members], self.cfg.image_thumbnail)
            except Exception as exc:  # noqa: BLE001
                summary.errors.append({"source": source.name, "file": folder, "error": str(exc)})
                continue
            member_info = []
            for m in members:
                archive = self.archive.store_file(m.path, {"source": source.name, "path": m.path})
                summary.archive_bytes_added += archive.stored_bytes_added
                summary.bytes_ingested += m.size
                member_info.append({"path": m.path, "sha256": m.sha256, "size": m.size,
                                    "archive_manifest_key": archive.manifest_key})
            for data in loaded:
                provenance = Provenance(
                    source_name=source.name, source_kind=source.kind, uri=uri, part=kind, sha256=combined,
                    size_bytes=sum(m.size for m in members), fetched_at=iso_now(), loader=data.loader,
                    loader_version=LOADER_VERSION, config_hash=self.settings.config_hash(),
                    native_backend=native.BACKEND, member_files=member_info)
                self._commit(source, uri, f"{Path(folder).name}:{kind}", self._domain(source, Path(members[0].path)),
                             data, combined, provenance, summary, cycle_id, snapshot=True)

    def _run_stream(self, source: SourceConfig, summary: IngestionSummary, cycle_id: str | None) -> None:
        stream = make_stream(source, self.cfg.stream_batch_size)
        key = f"{source.kind}:{source.name}"
        with self.db.session() as s:
            row = s.get(StreamOffsetRow, key)
            offset = dict(row.offset_json) if row else {}
        for batch in stream.poll(offset):
            if batch.data.table.num_rows == 0:
                offset = batch.offset
                continue
            archive = self.archive.store_bytes(batch.raw, {"source": source.name, "uri": batch.uri})
            summary.archive_bytes_added += archive.stored_bytes_added
            summary.bytes_ingested += len(batch.raw)
            provenance = Provenance(
                source_name=source.name, source_kind=source.kind, uri=batch.uri, part=batch.data.part,
                sha256=archive.sha256, size_bytes=len(batch.raw), fetched_at=iso_now(), loader=batch.data.loader,
                loader_version=LOADER_VERSION, config_hash=self.settings.config_hash(),
                archive_manifest_key=archive.manifest_key, native_backend=native.BACKEND, stream_offset=batch.offset)
            self._commit(source, batch.uri, f"{source.name}" + (f":{batch.data.part}" if batch.data.part else ""),
                         source.domain or source.name, batch.data, archive.sha256, provenance, summary, cycle_id,
                         snapshot=False)
            offset = batch.offset
            with self.db.session() as s:
                row = s.get(StreamOffsetRow, key)
                if row is None:
                    s.add(StreamOffsetRow(source=key, offset_json=offset, updated_at=utcnow()))
                else:
                    row.offset_json = offset
                    row.updated_at = utcnow()

    # -------------------------------------------------------------------------------------- versioning
    def _identify(self, dataset_id: str, data: LoadedData) -> tuple[pa.Table, int]:
        table = data.table
        if table.num_rows > self.cfg.max_records_per_dataset:
            data.warnings.append(f"truncated to {self.cfg.max_records_per_dataset} records")
            table = table.slice(0, self.cfg.max_records_per_dataset)
        rows = table.to_pylist()
        content = [record_hash(r) for r in rows]
        record_ids = [sha256_text(f"{dataset_id}:{c}")[:24] for c in content]
        seen: set[str] = set()
        keep = []
        for i, rid in enumerate(record_ids):
            if rid not in seen:
                seen.add(rid)
                keep.append(i)
        duplicates = len(record_ids) - len(keep)
        if duplicates:
            table = table.take(pa.array(keep))
            content = [content[i] for i in keep]
            record_ids = [record_ids[i] for i in keep]
        split = ["holdout" if is_holdout(c, self.cfg.holdout_fraction) else "train" for c in content]
        table = table.append_column("_record_id", pa.array(record_ids, pa.string()))
        table = table.append_column("_content_hash", pa.array(content, pa.string()))
        table = table.append_column("_split", pa.array(split, pa.string()))
        return table, duplicates

    def _commit(self, source: SourceConfig, uri: str, name: str, domain: str, data: LoadedData, content_sha: str,
                provenance: Provenance, summary: IngestionSummary, cycle_id: str | None, snapshot: bool) -> None:
        dataset_id = dataset_id_for(source.name, uri)
        version_id = version_id_for(dataset_id, content_sha)
        with self.db.session() as s:
            if s.get(DatasetVersionRow, version_id) is not None:
                summary.files_unchanged += 1
                return
            dataset = s.get(DatasetRow, dataset_id)
            parent = s.get(DatasetVersionRow, dataset.current_version_id) if dataset and dataset.current_version_id else None
            existing = set() if dataset is None else {r for (r,) in s.execute(
                select(RecordRow.id).where(RecordRow.dataset_id == dataset_id, RecordRow.removed.is_(False))).all()}
        table, duplicates = self._identify(dataset_id, data)
        summary.duplicates_removed += duplicates
        ids = table.column("_record_id").to_pylist()
        index = native.RecordIndex()
        index.add_many(list(existing))
        known = index.contains_many(ids)
        is_new = [not k for k in known]
        table = table.append_column("_is_new", pa.array(is_new, pa.bool_()))
        removed = sorted(existing - set(ids)) if snapshot else []
        previous_schema = DatasetSchema.from_dict(parent.schema_json) if parent else None
        schema = detect_schema(table, data.text_column)
        report = validate(table, schema, previous_schema, self.cfg.near_duplicate_threshold,
                          self.cfg.missing_value_alert, self.cfg.minhash_permutations, self.stats_engine)
        if report.status == "fail":
            summary.errors.append({"source": source.name, "file": uri, "error": "; ".join(report.issues)})
            return
        buffer = io.BytesIO()
        pq.write_table(table, buffer, compression="zstd")
        table_key = f"tables/{dataset_id}/{version_id}.parquet"
        self.store.put(table_key, buffer.getvalue())
        number = (parent.number + 1) if parent else 1
        provenance.parent_version_id = parent.id if parent else None
        n_new = int(sum(is_new))
        metadata = {**data.metadata, "warnings": data.warnings, "duplicates_removed": duplicates,
                    "columns": table.num_columns, "loader": data.loader}
        with self.db.session() as s:
            dataset = s.get(DatasetRow, dataset_id)
            if dataset is None:
                dataset = DatasetRow(id=dataset_id, name=name, source_name=source.name, uri=uri, domain=domain,
                                     modality=data.modality, exact_recovery=source.exact_recovery, created_at=utcnow())
                s.add(dataset)
            s.add(DatasetVersionRow(
                id=version_id, dataset_id=dataset_id, number=number, parent_version_id=provenance.parent_version_id,
                content_sha256=content_sha, size_bytes=provenance.size_bytes, n_records=table.num_rows,
                n_new_records=n_new, n_removed_records=len(removed), schema_json=schema.to_dict(),
                validation_json=report.to_dict(), provenance_json=provenance.to_dict(), metadata_json=metadata,
                archive_manifest_key=provenance.archive_manifest_key, table_key=table_key, cycle_id=cycle_id,
                created_at=utcnow()))
            s.flush()
            dataset.current_version_id = version_id
            dataset.updated_at = utcnow()
            dataset.modality = data.modality
            splits = table.column("_split").to_pylist()
            new_rows = [{"id": rid, "dataset_id": dataset_id, "first_version_id": version_id,
                         "last_version_id": version_id, "split": sp, "origin": "original", "removed": False,
                         "created_at": utcnow()} for rid, sp, new in zip(ids, splits, is_new) if new]
            for start in range(0, len(new_rows), 1000):
                s.execute(insert(RecordRow), new_rows[start:start + 1000])
            seen = [rid for rid, new in zip(ids, is_new) if not new]
            for start in range(0, len(seen), 500):
                s.execute(update(RecordRow).where(RecordRow.id.in_(seen[start:start + 500]))
                          .values(last_version_id=version_id))
            for start in range(0, len(removed), 500):
                s.execute(update(RecordRow).where(RecordRow.id.in_(removed[start:start + 500])).values(removed=True))
        self.db.audit("ingestion", "dataset.version", version_id, dataset=dataset_id, number=number, records=table.num_rows,
                      new=n_new, sha256=content_sha, source=source.name)
        summary.records_total += table.num_rows
        summary.records_new += n_new
        summary.versions.append({"dataset_id": dataset_id, "version_id": version_id, "name": name, "number": number,
                                 "modality": data.modality, "domain": domain, "records": table.num_rows, "new": n_new,
                                 "removed": len(removed), "validation": report.status, "issues": report.issues[:5]})

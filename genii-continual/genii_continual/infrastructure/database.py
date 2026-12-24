"""Relational system of record: SQLite for development, PostgreSQL in production (same schema via SQLAlchemy).

Tables are grouped by subsystem: datasets and records (ingestion), compression results, the knowledge graph,
hypotheses, models and evaluations, synthetic batches, memory items and procedures, cycles and telemetry, reports
and a hash-chained audit log used for training provenance.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from ..common.hashing import sha256_json, storage_json
from ..common.ids import new_id, utcnow


class DataString(TypeDecorator):
    """VARCHAR for text taken from the data (names, labels, aliases, paths): values longer than the column are
    truncated on the way in, identically for inserts and lookups. SQLite ignores VARCHAR lengths and PostgreSQL
    enforces them, so this keeps both backends behaving the same. Enumerated values (statuses, splits) use plain
    String columns wide enough that an overflow is a bug and raises."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        length = self.impl.length
        if isinstance(value, str) and length and len(value) > length:
            return value[:length]
        return value


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


def _now() -> datetime:
    return utcnow()


# ------------------------------------------------------------------------------------------------- ingestion

class DatasetRow(Base):
    __tablename__ = "datasets"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(DataString(300))
    source_name: Mapped[str] = mapped_column(DataString(120))
    uri: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(DataString(120), default="general")
    modality: Mapped[str] = mapped_column(String(40), default="tabular")
    exact_recovery: Mapped[bool] = mapped_column(Boolean, default=True)
    current_version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DatasetVersionRow(Base):
    __tablename__ = "dataset_versions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    parent_version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    n_records: Mapped[int] = mapped_column(Integer, default=0)
    n_new_records: Mapped[int] = mapped_column(Integer, default=0)
    n_removed_records: Mapped[int] = mapped_column(Integer, default=0)
    schema_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    archive_manifest_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    table_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default="ingested")  # ingested|compressed|synthesised|trained
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("dataset_id", "number"),)


class RecordRow(Base):
    """Index of every record ever seen. Content lives in the version's Parquet table; this row is the record's
    identity, split and origin, so that evaluation records can never leak into training."""

    __tablename__ = "records"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(40), index=True)
    first_version_id: Mapped[str] = mapped_column(String(40))
    last_version_id: Mapped[str] = mapped_column(String(40))
    split: Mapped[str] = mapped_column(String(20), index=True)  # train | holdout
    origin: Mapped[str] = mapped_column(String(20), default="original")  # original | synthetic | derived
    removed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class StreamOffsetRow(Base):
    __tablename__ = "stream_offsets"
    source: Mapped[str] = mapped_column(DataString(1000), primary_key=True)
    offset_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ------------------------------------------------------------------------------------------------- compression

class CompressionResultRow(Base):
    __tablename__ = "compression_results"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("cr"))
    version_id: Mapped[str] = mapped_column(String(40), index=True)
    method: Mapped[str] = mapped_column(String(60))
    lossless: Mapped[bool] = mapped_column(Boolean, default=False)
    original_bytes: Mapped[int] = mapped_column(Integer, default=0)
    compressed_bytes: Mapped[int] = mapped_column(Integer, default=0)
    ratio: Mapped[float] = mapped_column(Float, default=1.0)
    reconstruction_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    semantic_retention: Mapped[float | None] = mapped_column(Float, nullable=True)
    retrieval_accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)
    downstream_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    artifact_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ------------------------------------------------------------------------------------------------- knowledge graph

class KGNodeRow(Base):
    __tablename__ = "kg_nodes"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    key: Mapped[str] = mapped_column(DataString(300), unique=True)  # canonical normalised name
    label: Mapped[str] = mapped_column(DataString(300))
    concept: Mapped[str] = mapped_column(DataString(120), default="entity")  # entity type / concept class
    description: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    status: Mapped[str] = mapped_column(String(30), default="source_asserted")
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    datasets_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    sources_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    importance: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class KGNodeVersionRow(Base):
    __tablename__ = "kg_node_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_id: Mapped[str] = mapped_column(String(40), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    change: Mapped[str] = mapped_column(DataString(200), default="")
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class KGAliasRow(Base):
    __tablename__ = "kg_aliases"
    alias: Mapped[str] = mapped_column(DataString(300), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(40), index=True)


class KGEdgeRow(Base):
    __tablename__ = "kg_edges"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    src_id: Mapped[str] = mapped_column(String(40), index=True)
    dst_id: Mapped[str] = mapped_column(String(40), index=True)
    rel_type: Mapped[str] = mapped_column(DataString(120), index=True)
    status: Mapped[str] = mapped_column(String(30), default="source_asserted", index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    strength: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    support: Mapped[int] = mapped_column(Integer, default=1)
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("src_id", "dst_id", "rel_type"),)


class KGEvidenceRow(Base):
    __tablename__ = "kg_evidence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    edge_id: Mapped[str | None] = mapped_column(String(40), index=True, nullable=True)
    claim_id: Mapped[str | None] = mapped_column(String(40), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(40))  # text_extraction | table_row | statistical_test | verification
    dataset_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    record_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    statement: Mapped[str] = mapped_column(Text, default="")
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class KGClaimRow(Base):
    """An attribute value asserted for an entity by one source. Competing values are kept side by side."""

    __tablename__ = "kg_claims"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(40), index=True)
    attribute: Mapped[str] = mapped_column(DataString(120), index=True)
    value_text: Mapped[str] = mapped_column(Text)
    value_num: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(DataString(40), nullable=True)
    canonical_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    canonical_unit: Mapped[str | None] = mapped_column(DataString(40), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="source_asserted", index=True)
    origin: Mapped[str] = mapped_column(String(20), default="original")
    support: Mapped[int] = mapped_column(Integer, default=1)
    dataset_ids_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class HypothesisRow(Base):
    __tablename__ = "hypotheses"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))  # granger | correlation | gap | text
    statement: Mapped[str] = mapped_column(Text)
    edge_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    dataset_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    test_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # how to re-test it on new data
    status: Mapped[str] = mapped_column(String(40), default="open", index=True)  # open | verified | rejected
    evidence_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolved_cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ------------------------------------------------------------------------------------------------- learning

class TaskRow(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    dataset_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    domain: Mapped[str] = mapped_column(DataString(120))
    kind: Mapped[str] = mapped_column(String(30), default="records")  # records | facts
    created_cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    n_train: Mapped[int] = mapped_column(Integer, default=0)
    n_holdout: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ModelVersionRow(Base):
    __tablename__ = "model_versions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    adapter: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(40), default="candidate", index=True)  # candidate|production|rejected|archived
    checkpoint_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    param_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    n_parameters: Mapped[int] = mapped_column(Integer, default=0)
    n_parameters_updated: Mapped[int] = mapped_column(Integer, default=0)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    objective: Mapped[float | None] = mapped_column(Float, nullable=True)
    decision_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EvaluationRow(Base):
    __tablename__ = "evaluations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_version_id: Mapped[str] = mapped_column(String(40), index=True)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    task_id: Mapped[str] = mapped_column(String(80), index=True)
    metric: Mapped[str] = mapped_column(String(60))
    value: Mapped[float] = mapped_column(Float)
    n: Mapped[int] = mapped_column(Integer, default=0)
    split: Mapped[str] = mapped_column(String(40), default="holdout")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SyntheticBatchRow(Base):
    __tablename__ = "synthetic_batches"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    generator: Mapped[str] = mapped_column(String(60))
    source_dataset_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    n_generated: Mapped[int] = mapped_column(Integer, default=0)
    n_approved: Mapped[int] = mapped_column(Integer, default=0)
    qc_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    artifact_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    used_in_training: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ------------------------------------------------------------------------------------------------- memory

class MemoryItemRow(Base):
    __tablename__ = "memory_items"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    tier: Mapped[str] = mapped_column(String(40), index=True)  # raw|compressed|semantic|procedural|neural
    kind: Mapped[str] = mapped_column(String(40))
    ref_key: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(DataString(200), default="", index=True)
    entities_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    source_refs_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    dataset_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    item_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    importance: Mapped[float] = mapped_column(Float, default=0.0)
    access_count: Mapped[int] = mapped_column(Integer, default=0)
    last_access: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ProcedureRow(Base):
    """Procedural memory: a method that worked, in which context, and how well."""

    __tablename__ = "procedures"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)  # codec | strategy | extraction_pattern | transform
    context_key: Mapped[str] = mapped_column(DataString(200), index=True)
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    total_gain: Mapped[float] = mapped_column(Float, default=0.0)
    last_gain: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ------------------------------------------------------------------------------------------------- cycles & telemetry

class CycleRow(Base):
    __tablename__ = "cycles"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, unique=True)
    mode: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(40), default="running", index=True)  # running|paused|completed|failed
    planned_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    plan_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    objective_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config_hash: Mapped[str] = mapped_column(String(32), default="")
    seed: Mapped[int] = mapped_column(Integer, default=0)


class StageRunRow(Base):
    __tablename__ = "stage_runs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    cycle_id: Mapped[str] = mapped_column(ForeignKey("cycles.id"), index=True)
    stage: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(40), default="pending")  # pending|running|paused|completed|failed|skipped
    planned_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    work_total: Mapped[int] = mapped_column(Integer, default=0)
    work_done: Mapped[int] = mapped_column(Integer, default=0)
    compute_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (UniqueConstraint("cycle_id", "stage"),)


class WorkUnitRow(Base):
    """A resumable unit of stage work. A paused or interrupted stage skips the units already completed."""

    __tablename__ = "work_units"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stage_run_id: Mapped[str] = mapped_column(String(40), index=True)
    key: Mapped[str] = mapped_column(DataString(300))
    status: Mapped[str] = mapped_column(String(40), default="pending")  # pending|done|failed|deferred
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("stage_run_id", "key"),)


class MetricRow(Base):
    __tablename__ = "metrics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cycle_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    value: Mapped[float] = mapped_column(Float)
    tags_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class ReportRow(Base):
    __tablename__ = "reports"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    cycle_id: Mapped[str] = mapped_column(String(40), index=True)
    json_key: Mapped[str] = mapped_column(Text)
    markdown_key: Mapped[str] = mapped_column(Text)
    html_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ControlRow(Base):
    __tablename__ = "control"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditEventRow(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(80), index=True)
    target: Mapped[str] = mapped_column(String(200), default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


Index("ix_metrics_name_time", MetricRow.name, MetricRow.recorded_at)


# ------------------------------------------------------------------------------------------------- access

class Database:
    def __init__(self, url: str, echo: bool = False) -> None:
        kwargs: dict[str, Any] = {"echo": echo, "future": True, "json_serializer": storage_json}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 60}
        else:
            kwargs["pool_pre_ping"] = True
        self.url = url
        self.engine: Engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragmas(dbapi_connection: Any, _record: Any) -> None:  # pragma: no cover - driver hook
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)

    @property
    def dialect(self) -> str:
        return self.engine.dialect.name

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._sessions()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # -- control flags (pause / resume / requests from the API and CLI)
    def get_control(self, key: str, default: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.session() as s:
            row = s.get(ControlRow, key)
            return dict(row.value_json) if row else dict(default or {})

    def set_control(self, key: str, value: dict[str, Any]) -> None:
        with self.session() as s:
            row = s.get(ControlRow, key)
            if row is None:
                s.add(ControlRow(key=key, value_json=value, updated_at=utcnow()))
            else:
                row.value_json = value
                row.updated_at = utcnow()

    # -- telemetry
    def record_metric(self, name: str, value: float, cycle_id: str | None = None, stage: str | None = None,
                      **tags: Any) -> None:
        with self.session() as s:
            s.add(MetricRow(name=name, value=float(value), cycle_id=cycle_id, stage=stage, tags_json=tags))

    def record_metrics(self, values: dict[str, float], cycle_id: str | None = None, stage: str | None = None,
                       **tags: Any) -> None:
        with self.session() as s:
            for name, value in values.items():
                if value is None:
                    continue
                s.add(MetricRow(name=name, value=float(value), cycle_id=cycle_id, stage=stage, tags_json=tags))

    # -- audit chain
    def audit(self, actor: str, action: str, target: str = "", **details: Any) -> str:
        actor, action, target = str(actor)[:80], str(action)[:80], str(target)[:200]
        with self.session() as s:
            last = s.execute(select(AuditEventRow).order_by(AuditEventRow.id.desc()).limit(1)).scalar_one_or_none()
            prev = last.hash if last else "0" * 64
            at = utcnow()
            body = {"at": at.isoformat(), "actor": actor, "action": action, "target": target, "details": details,
                    "prev": prev}
            digest = sha256_json(body)
            s.add(AuditEventRow(at=at, actor=actor, action=action, target=target, details_json=json.loads(
                json.dumps(details, default=str)), prev_hash=prev, hash=digest))
            return digest

    def verify_audit_chain(self) -> tuple[bool, int]:
        """Recompute the hash chain; returns (intact, events checked)."""
        with self.session() as s:
            prev = "0" * 64
            count = 0
            for row in s.execute(select(AuditEventRow).order_by(AuditEventRow.id)).scalars():
                at = row.at.isoformat() if row.at.tzinfo else row.at.replace(tzinfo=utcnow().tzinfo).isoformat()
                body = {"at": at, "actor": row.actor, "action": row.action, "target": row.target,
                        "details": row.details_json, "prev": prev}
                if row.prev_hash != prev or sha256_json(body) != row.hash:
                    return False, count
                prev = row.hash
                count += 1
            return True, count

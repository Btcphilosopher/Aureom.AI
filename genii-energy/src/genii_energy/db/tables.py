"""All tables. Physical quantities are in the internal units; the column name or the series row carries the unit."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from genii_energy.db.base import Base, Json, Row
from genii_energy.model.components import KINDS

MODES = ("live", "historical", "replay", "simulation")


def org() -> Mapped[str]:
    return mapped_column(String(32), ForeignKey("organisations.id", ondelete="CASCADE"), index=True)


# --- Identity ---


class Organisation(Row, Base):
    __tablename__ = "organisations"
    name: Mapped[str] = mapped_column(String(120))
    require_mfa: Mapped[bool] = mapped_column(default=False)
    require_second_person: Mapped[bool] = mapped_column(default=True)


class User(Row, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(200))
    must_change_password: Mapped[bool] = mapped_column(default=False)
    totp_secret: Mapped[str | None] = mapped_column(Text)
    """Encrypted."""
    totp_confirmed: Mapped[bool] = mapped_column(default=False)
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    failed_logins: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]
    active: Mapped[bool] = mapped_column(default=True)


class Membership(Row, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("organisation_id", "user_id"), CheckConstraint("role IN ('viewer','engineer','reviewer','admin')", name="role"))
    organisation_id: Mapped[str] = org()
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))


class SignIn(Row, Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    organisation_id: Mapped[str] = org()
    expires_at: Mapped[datetime]
    mfa_passed: Mapped[bool] = mapped_column(default=False)


class AuditRecord(Base):
    __tablename__ = "audit_records"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    organisation_id: Mapped[str] = org()
    number: Mapped[int] = mapped_column(Integer)
    at: Mapped[datetime]
    user_id: Mapped[str | None] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(254))
    action: Mapped[str] = mapped_column(String(64), index=True)
    object_type: Mapped[str] = mapped_column(String(32), default="")
    object_id: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    previous_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (UniqueConstraint("organisation_id", "number"),)


# --- Models ---


class EnergyModel(Row, Base):
    __tablename__ = "energy_models"
    organisation_id: Mapped[str] = org()
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    template: Mapped[str | None] = mapped_column(String(64))
    synthetic: Mapped[bool] = mapped_column(default=False)
    archived: Mapped[bool] = mapped_column(default=False)
    current_version: Mapped[int] = mapped_column(default=1)
    created_by: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[datetime]


class ModelVersion(Row, Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("model_id", "number"),)
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    number: Mapped[int]
    parent: Mapped[int | None]
    document: Mapped[dict[str, Any]]
    digest: Mapped[str] = mapped_column(String(64), index=True)
    operations: Mapped[list[Any]] = mapped_column(default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    maturity: Mapped[str] = mapped_column(String(32), default="conceptual")
    author_id: Mapped[str | None] = mapped_column(String(32))
    author: Mapped[str] = mapped_column(String(254), default="")


class Approval(Row, Base):
    __tablename__ = "approvals"
    organisation_id: Mapped[str] = org()
    version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"), index=True)
    level: Mapped[str] = mapped_column(String(32))
    decision: Mapped[str] = mapped_column(String(16))
    user_id: Mapped[str] = mapped_column(String(32))
    reviewer: Mapped[str] = mapped_column(String(254))
    comment: Mapped[str] = mapped_column(Text)
    certificate: Mapped[str] = mapped_column(String(200), default="")


class Scenario(Row, Base):
    __tablename__ = "scenarios"
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    study: Mapped[str] = mapped_column(String(64))
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    operations: Mapped[list[Any]] = mapped_column(default=list)
    """Changes the scenario makes to the model before the study. The model itself stays as it is."""


class Asset(Row, Base):
    """One row per component of the current version of each model. Written only together with a version."""

    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("model_id", "component_id"), Index("ix_assets_org_kind", "organisation_id", "kind"))
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    version: Mapped[int]
    component_id: Mapped[str] = mapped_column(String(63))
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(24))
    source: Mapped[str] = mapped_column(String(16))
    lon: Mapped[float | None]
    lat: Mapped[float | None]


ASSET_TABLES = {
    "substation": "substations", "bus": "buses", "line": "transmission_lines", "transformer": "transformers", "hvdc_link": "interconnectors", "switch": "switches", "shunt": "shunts",
    "external_grid": "grid_connections", "generator": "generators", "wind_farm": "wind_farms", "solar_farm": "solar_arrays", "storage": "storage_units", "electrolyser": "electrolysers",
    "hydrogen_node": "hydrogen_nodes", "hydrogen_store": "hydrogen_stores", "hydrogen_pipeline": "pipelines", "load": "loads", "distribution_network": "distribution_networks",
}  # fmt: skip
COMMON = {"id", "kind", "name", "status", "location", "provenance", "assumed", "protection", "tags", "notes"}


def _column(name: str, annotation: Any) -> Column[Any]:
    text = str(annotation)
    if annotation in (float, float | None):
        return Column(name, Float)
    if annotation in (int, int | None):
        return Column(name, Integer)
    if annotation is bool:
        return Column(name, Boolean)
    if annotation in (str, str | None) or "Literal" in text:
        return Column(name, String(160))
    return Column(name, Json)


# A typed table for each kind of component, with the columns its class defines.
TYPED: dict[str, Table] = {
    kind: Table(
        ASSET_TABLES[kind], Base.metadata,
        Column("asset_id", String(32), ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
        *(_column(n, i.annotation) for n, i in cls.model_fields.items() if n not in COMMON),
    )
    for kind, cls in KINDS.items()
}  # fmt: skip


# --- Studies and jobs ---


class StudyRun(Row, Base):
    __tablename__ = "study_runs"
    __table_args__ = (Index("ix_runs_org_created", "organisation_id", "created_at"),)
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    version: Mapped[int | None]
    model_digest: Mapped[str | None] = mapped_column(String(64))
    message_id: Mapped[str | None] = mapped_column(String(32), index=True)
    scenario_id: Mapped[str | None] = mapped_column(String(32))
    demonstration_id: Mapped[str | None] = mapped_column(String(32), index=True)
    study: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(160))
    agent: Mapped[str] = mapped_column(String(32))
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    """queued, running, done, failed or cancelled"""
    status: Mapped[str | None] = mapped_column(String(16))
    """What the engine says: ok, infeasible, not_converged or failed"""
    verdict: Mapped[str | None] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text, default="")
    engine: Mapped[str] = mapped_column(String(160), default="")
    kpis: Mapped[list[Any]] = mapped_column(default=list)
    result: Mapped[dict[str, Any] | None] = mapped_column(Json)
    error: Mapped[str] = mapped_column(Text, default="")
    seconds: Mapped[float | None]
    finished_at: Mapped[datetime | None]
    requested_by: Mapped[str | None] = mapped_column(String(32))


class Job(Row, Base):
    """The queue: a study run, an instruction, a report or an ingestion that a worker has to do."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "state", "created_at"),)
    organisation_id: Mapped[str] = org()
    kind: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[str] = mapped_column(String(32), index=True)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    worker: Mapped[str] = mapped_column(String(64), default="")
    lease_until: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    finished_at: Mapped[datetime | None]


class Change(Base):
    """What open pages should look at again. Written with the change, read by the WebSocket."""

    __tablename__ = "changes"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    organisation_id: Mapped[str] = org()
    at: Mapped[datetime]
    topic: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


# --- Series ---


class Series(Row, Base):
    __tablename__ = "series"
    __table_args__ = (CheckConstraint("mode IN ('live','historical','replay','simulation')", name="mode"), CheckConstraint("source <> ''", name="source"), Index("ix_series_lookup", "organisation_id", "mode", "quantity"))
    organisation_id: Mapped[str] = org()
    key: Mapped[str] = mapped_column(String(160))
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[str] = mapped_column(String(64))
    """generation, demand, price, carbon_intensity, frequency, wind_speed ..."""
    unit: Mapped[str] = mapped_column(String(24))
    mode: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(160))
    synthetic: Mapped[bool] = mapped_column(default=False)
    connector: Mapped[str | None] = mapped_column(String(48))
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"))
    component_id: Mapped[str | None] = mapped_column(String(63))
    region: Mapped[str] = mapped_column(String(64), default="")
    interval_minutes: Mapped[int | None]
    fetched_at: Mapped[datetime | None]
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Measurement(Base):
    __tablename__ = "measurements"
    series_id: Mapped[str] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), primary_key=True)
    at: Mapped[datetime] = mapped_column(primary_key=True)
    value: Mapped[float | None]
    quality: Mapped[str] = mapped_column(String(16), default="good")


class MarketProduct(Row, Base):
    __tablename__ = "market_products"
    __table_args__ = (UniqueConstraint("series_id"),)
    organisation_id: Mapped[str] = org()
    series_id: Mapped[str] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"))
    market: Mapped[str] = mapped_column(String(48))
    region: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3))
    delivery_period: Mapped[str] = mapped_column(String(48))
    product: Mapped[str] = mapped_column(String(64))


# --- Operations, documents ---


class MaintenanceRecord(Row, Base):
    __tablename__ = "maintenance_records"
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[str] = mapped_column(String(63), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    planned_start: Mapped[datetime | None]
    planned_end: Mapped[datetime | None]
    state: Mapped[str] = mapped_column(String(16), default="planned")
    cost_gbp: Mapped[float | None]
    author: Mapped[str] = mapped_column(String(254), default="")


class OperationalEvent(Row, Base):
    __tablename__ = "operational_events"
    __table_args__ = (CheckConstraint("mode IN ('live','historical','replay','simulation')", name="mode"),)
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[str | None] = mapped_column(String(63))
    at: Mapped[datetime]
    mode: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    run_id: Mapped[str | None] = mapped_column(String(32))


class EmissionFactor(Row, Base):
    __tablename__ = "emission_factors"
    organisation_id: Mapped[str] = org()
    key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160))
    scope: Mapped[int]
    value: Mapped[float]
    unit: Mapped[str] = mapped_column(String(32))
    year: Mapped[int | None]
    source: Mapped[str] = mapped_column(String(300))


class Document(Row, Base):
    __tablename__ = "documents"
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[str | None] = mapped_column(String(63))
    name: Mapped[str] = mapped_column(String(200))
    media_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes]
    author: Mapped[str] = mapped_column(String(254), default="")


class Report(Row, Base):
    __tablename__ = "reports"
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"), index=True)
    version: Mapped[int | None]
    title: Mapped[str] = mapped_column(String(200))
    introduction: Mapped[str] = mapped_column(Text, default="")
    parts: Mapped[list[Any]] = mapped_column(default=list)
    """The study runs in order: run_id, title and text"""
    state: Mapped[str] = mapped_column(String(16), default="queued")
    error: Mapped[str] = mapped_column(Text, default="")
    html: Mapped[bytes | None]
    pdf: Mapped[bytes | None]
    author: Mapped[str] = mapped_column(String(254), default="")


class Demonstration(Row, Base):
    __tablename__ = "demonstrations"
    organisation_id: Mapped[str] = org()
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="CASCADE"))
    report_id: Mapped[str | None] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), default="queued")
    steps: Mapped[list[Any]] = mapped_column(default=list)
    error: Mapped[str] = mapped_column(Text, default="")
    requested_by: Mapped[str | None] = mapped_column(String(32))


# --- Integration ---


class ConnectorConfig(Row, Base):
    __tablename__ = "connectors"
    __table_args__ = (UniqueConstraint("organisation_id", "key"),)
    organisation_id: Mapped[str] = org()
    key: Mapped[str] = mapped_column(String(48))
    enabled: Mapped[bool] = mapped_column(default=False)
    options: Mapped[dict[str, Any]] = mapped_column(default=dict)
    credential: Mapped[str | None] = mapped_column(Text)
    """Encrypted."""
    state: Mapped[str] = mapped_column(String(16), default="untested")
    """untested, connected or failed"""
    tested_at: Mapped[datetime | None]
    message: Mapped[str] = mapped_column(Text, default="")


class Ingestion(Row, Base):
    __tablename__ = "ingestions"
    organisation_id: Mapped[str] = org()
    connector: Mapped[str] = mapped_column(String(48), index=True)
    feed: Mapped[str] = mapped_column(String(64))
    parameters: Mapped[dict[str, Any]] = mapped_column(default=dict)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    url: Mapped[str] = mapped_column(Text, default="")
    rows: Mapped[int] = mapped_column(default=0)
    quality: Mapped[dict[str, Any]] = mapped_column(default=dict)
    series_ids: Mapped[list[Any]] = mapped_column(default=list)
    error: Mapped[str] = mapped_column(Text, default="")
    source_time: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


# --- Conversation ---


class Conversation(Row, Base):
    __tablename__ = "conversations"
    organisation_id: Mapped[str] = org()
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    model_id: Mapped[str | None] = mapped_column(ForeignKey("energy_models.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(160), default="New conversation")
    focus: Mapped[list[Any]] = mapped_column(default=list)
    last_study: Mapped[dict[str, Any] | None] = mapped_column(Json)
    last_runs: Mapped[list[Any]] = mapped_column(default=list)
    updated_at: Mapped[datetime]


class ChatMessage(Row, Base):
    __tablename__ = "messages"
    organisation_id: Mapped[str] = org()
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    stage: Mapped[str] = mapped_column(String(48), default="")
    reply: Mapped[str] = mapped_column(Text, default="")
    model_id: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int | None]
    run_ids: Mapped[list[Any]] = mapped_column(default=list)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    """Plan, stages, agent messages, findings, assumptions, questions and next steps"""
    error: Mapped[str] = mapped_column(Text, default="")
    finished_at: Mapped[datetime | None]

"""API request and response schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Headline(BaseModel):
    """The dashboard's headline metrics. Every value is measured; None means 'not measured yet'."""

    total_records_processed: int | None = None
    current_records: int | None = None
    total_dataset_bytes: int | None = None
    lossless_bytes: int | None = None
    compressed_bytes: int | None = None
    compression_ratio: float | None = None
    representation_ratio: float | None = None
    unique_concepts: int | None = None
    kg_nodes: int | None = None
    kg_edges: int | None = None
    kg_claims: int | None = None
    kg_contested: int | None = None
    training_examples: int | None = None
    synthetic_examples_approved: int | None = None
    model_parameters: int | None = None
    model_parameters_updated: int | None = None
    training_tokens_per_second: float | None = None
    training_steps_per_second: float | None = None
    gpu: list[dict[str, Any]] = Field(default_factory=list)
    process_rss_bytes: int | None = None
    system_memory_fraction: float | None = None
    cpu_percent: float | None = None
    knowledge_retention: float | None = None
    validation_performance: float | None = None
    retrieval_recall: float | None = None
    benchmark_score: float | None = None
    forgetting: float | None = None
    objective_j: float | None = None


class StageRunOut(BaseModel):
    stage: str
    status: str
    planned_start: str
    planned_end: str
    started_at: str | None = None  # wall clock
    ended_at: str | None = None
    cycle_time_start: str | None = None  # on the cycle's clock (same axis as planned_*; differs when accelerated)
    cycle_time_end: str | None = None
    compute_seconds: float = 0.0
    work_done: int = 0
    work_total: int = 0
    error: str | None = None


class CycleProgress(BaseModel):
    cycle_id: str | None = None
    number: int | None = None
    status: str | None = None
    mode: str | None = None
    time_scale: float | None = None
    current_stage: str | None = None
    stages_completed: int = 0
    stages_total: int = 8
    time_fraction: float | None = None
    virtual_now: str | None = None
    heartbeat: str | None = None
    heartbeat_age_seconds: float | None = None
    paused: bool = False
    cycle_start: str | None = None  # the cycle's 24 h window on its own clock
    cycle_end: str | None = None
    timeline: list[StageRunOut] = Field(default_factory=list)


class StatusOut(BaseModel):
    engine: dict[str, Any]
    cycle: CycleProgress
    headline: Headline
    production_model: dict[str, Any] | None = None
    awaiting_approval: list[dict[str, Any]] = Field(default_factory=list)


class ControlIn(BaseModel):
    reason: str = ""


class DecisionIn(BaseModel):
    reason: str = ""


class SearchIn(BaseModel):
    query: str | None = None
    k: int = 10
    entity: str | None = None
    source: str | None = None
    subject: str | None = None
    kind: str | None = None
    date_from: str | None = None
    date_to: str | None = None

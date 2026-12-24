"""Configuration: config.yaml, validated with Pydantic, overridable from the environment.

Environment overrides use ``GENII_CONTINUAL__SECTION__KEY=value``; values are parsed as YAML so that numbers,
booleans and lists keep their types. ``GENII_CONTINUAL_HOME`` sets the workspace and ``GENII_CONTINUAL_CONFIG``
points at another configuration file.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

PACKAGE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PACKAGE_DIR / "config.yaml"
ENV_PREFIX = "GENII_CONTINUAL__"

STAGE_ORDER = (
    "ingestion",
    "compression",
    "synthesis",
    "training",
    "relearning",
    "synthetic_expansion",
    "evaluation",
    "consolidation",
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class DatabaseConfig(_Model):
    url: str = "sqlite:///{workspace}/genii_continual.db"
    echo: bool = False


class ObjectStoreConfig(_Model):
    kind: Literal["local", "s3"] = "local"
    bucket: str | None = None
    endpoint_url: str | None = None
    prefix: str = "genii-continual"


class ChunkingConfig(_Model):
    enabled: bool = True
    min_size: int = 2048
    avg_size: int = 8192
    max_size: int = 65536


class Neo4jConfig(_Model):
    uri: str = "bolt://localhost:7687"
    user: str = "neo4j"
    password_env: str = "GENII_NEO4J_PASSWORD"


class StorageConfig(_Model):
    object_store: ObjectStoreConfig = Field(default_factory=ObjectStoreConfig)
    archive_codec: Literal["zstd", "lz4", "brotli", "none"] = "zstd"
    archive_level: int = 19
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    vector_backend: Literal["numpy", "ivfpq", "faiss", "qdrant"] = "numpy"
    qdrant_url: str | None = None
    graph_backend: Literal["sql", "neo4j"] = "sql"
    neo4j: Neo4jConfig = Field(default_factory=Neo4jConfig)


class SourceConfig(_Model):
    name: str
    kind: Literal["directory", "file", "jsonl_stream", "http", "sql", "qdrant", "faiss"] = "directory"
    path: str | None = None
    recursive: bool = True
    url: str | None = None
    items_path: str | None = None
    cursor_param: str | None = None
    cursor_field: str | None = None
    tables: list[str] | None = None
    incremental_column: str | None = None
    collection: str | None = None
    domain: str | None = None
    exact_recovery: bool = True
    headers_env: str | None = None


class StageWindow(_Model):
    start: str
    end: str

    def bounds_hours(self) -> tuple[float, float]:
        def parse(value: str) -> float:
            hours, minutes = value.split(":")
            return int(hours) + int(minutes) / 60.0

        start, end = parse(self.start), parse(self.end)
        if end <= start:
            end += 24.0
        return start, end


class CycleConfig(_Model):
    mode: Literal["realtime", "accelerated", "continuous"] = "realtime"
    time_scale: float = 1.0
    timezone: str = "UTC"
    dynamic_allocation: bool = True
    allow_early_start: bool = True
    min_window_fraction: float = 0.25
    idle_poll_seconds: float = 5.0
    stages: dict[str, StageWindow] = Field(default_factory=dict)

    @field_validator("stages")
    @classmethod
    def _all_stages(cls, value: dict[str, StageWindow]) -> dict[str, StageWindow]:
        defaults = {
            "ingestion": ("00:00", "03:00"),
            "compression": ("03:00", "06:00"),
            "synthesis": ("06:00", "09:00"),
            "training": ("09:00", "13:00"),
            "relearning": ("13:00", "16:00"),
            "synthetic_expansion": ("16:00", "19:00"),
            "evaluation": ("19:00", "22:00"),
            "consolidation": ("22:00", "24:00"),
        }
        merged = {name: StageWindow(start=s, end=e) for name, (s, e) in defaults.items()}
        merged.update(value)
        unknown = set(merged) - set(STAGE_ORDER)
        if unknown:
            raise ValueError(f"unknown cycle stages: {sorted(unknown)}")
        return {name: merged[name] for name in STAGE_ORDER}


class IngestionConfig(_Model):
    text_chunk_chars: int = 700
    max_records_per_dataset: int = 250_000
    holdout_fraction: float = 0.2
    near_duplicate_threshold: float = 0.8
    minhash_permutations: int = 128
    missing_value_alert: float = 0.3
    max_file_mb: int = 2048
    image_thumbnail: int = 16
    stream_batch_size: int = 500


class EmbeddingConfig(_Model):
    backend: Literal["hashing", "learned", "sentence_transformers"] = "hashing"
    dim: int = 256
    model_name: str | None = None


class SemanticCompressionConfig(_Model):
    enabled: bool = True
    similarity_threshold: float = 0.72
    min_cluster_size: int = 2


class StatisticalCompressionConfig(_Model):
    enabled: bool = True
    backend: Literal["numpy", "jax"] = "numpy"
    pca_variance: float = 0.95
    redundancy_correlation: float = 0.98
    sparse_atoms: int = 16
    max_rows: int = 50_000


class NeuralCompressionConfig(_Model):
    enabled: bool = True
    kind: Literal["ae", "vae", "vq"] = "vae"
    latent_dim: int = 8
    epochs: int = 80
    codebook_size: int = 64


class PQConfig(_Model):
    subspaces: int = 8
    centroids: int = 32


class KnowledgeCompressionConfig(_Model):
    enabled: bool = True
    embedding_dim: int = 32
    epochs: int = 150


class CompressionConfig(_Model):
    lossless_codecs: list[str] = Field(default_factory=lambda: ["zstd", "lz4", "brotli"])
    zstd_level: int = 19
    train_zstd_dictionary: bool = True
    semantic: SemanticCompressionConfig = Field(default_factory=SemanticCompressionConfig)
    statistical: StatisticalCompressionConfig = Field(default_factory=StatisticalCompressionConfig)
    neural: NeuralCompressionConfig = Field(default_factory=NeuralCompressionConfig)
    product_quantisation: PQConfig = Field(default_factory=PQConfig)
    knowledge: KnowledgeCompressionConfig = Field(default_factory=KnowledgeCompressionConfig)


class SynthesisConfig(_Model):
    entity_resolution_threshold: float = 0.9
    correlation_min: float = 0.6
    mutual_information_min: float = 0.25
    significance_alpha: float = 0.01
    granger_max_lag: int = 4
    corroboration_sources: int = 2
    numeric_tolerance: float = 0.02
    ontology: dict[str, list[str]] = Field(default_factory=dict)


class ModelConfig(_Model):
    adapter: Literal["genii_specialist", "huggingface", "genii_remote"] = "genii_specialist"
    d_model: int = 128
    n_layers: int = 3
    n_heads: int = 4
    d_ff: int = 384
    context: int = 128
    dropout: float = 0.05
    moe_experts: int = 0
    moe_top_k: int = 2
    attention: Literal["full", "local", "strided"] = "full"
    attention_window: int = 32
    hf_model_path: str | None = None
    hf_lora_targets: list[str] = Field(default_factory=lambda: ["q_proj", "v_proj", "c_attn"])
    remote_url: str | None = None
    remote_token_env: str = "GENII_PLATFORM_TOKEN"


class LoRAConfig(_Model):
    rank: int = 8
    alpha: float = 16.0
    merge_on_consolidation: bool = True


class ReplayConfig(_Model):
    capacity: int = 3000
    ratio: float = 0.4
    priority_exponent: float = 0.6


class EWCConfig(_Model):
    lambda_: float = Field(40.0, alias="lambda")
    fisher_samples: int = 96
    online_gamma: float = 0.9


class LwFConfig(_Model):
    temperature: float = 2.0
    weight: float = 0.5


class DistillationConfig(_Model):
    temperature: float = 2.0
    weight: float = 0.7
    student_d_model: int = 96


class CurriculumConfig(_Model):
    pacing: Literal["linear", "root", "step"] = "root"
    start_fraction: float = 0.3


class PromotionConfig(_Model):
    # gated: a candidate becomes production only if every gate passes (no regression beyond max_task_regression on
    #        any task, objective gain, independent validation); manual: candidates that pass wait for an operator.
    mode: Literal["gated", "manual"] = "gated"
    max_task_regression: float = 0.03
    min_objective_gain: float = 0.0
    require_independent_validation: bool = True
    validation_alpha: float = 0.05


class LearningConfig(_Model):
    model: ModelConfig = Field(default_factory=ModelConfig)
    strategies: list[str] = Field(default_factory=lambda: ["replay", "ewc", "lwf", "curriculum"])
    lora: LoRAConfig = Field(default_factory=LoRAConfig)
    steps_per_task: int = 240
    relearning_steps: int = 160
    batch_size: int = 24
    learning_rate: float = 0.002
    weight_decay: float = 0.01
    warmup_steps: int = 20
    replay: ReplayConfig = Field(default_factory=ReplayConfig)
    ewc: EWCConfig = Field(default_factory=EWCConfig)
    lwf: LwFConfig = Field(default_factory=LwFConfig)
    distillation: DistillationConfig = Field(default_factory=DistillationConfig)
    curriculum: CurriculumConfig = Field(default_factory=CurriculumConfig)
    promotion: PromotionConfig = Field(default_factory=PromotionConfig)

    @field_validator("strategies")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        known = {"naive", "replay", "ewc", "lwf", "distillation", "lora", "online", "curriculum"}
        unknown = set(value) - known
        if unknown:
            raise ValueError(f"unknown learning strategies {sorted(unknown)}; known: {sorted(known)}")
        return value


class SyntheticConfig(_Model):
    generators: list[str] = Field(default_factory=lambda: ["programmatic", "copula", "vae", "agent_based"])
    per_dataset: int = 120
    max_training_fraction: float = 0.2
    min_distance_to_record: float = 0.1
    drift_alpha: float = 0.001
    min_coverage: float = 0.3
    use_hypotheses_in_training: bool = False


class ObjectiveConfig(_Model):
    alpha: float = 1.0
    beta: float = 1.0
    gamma: float = 0.5
    delta: float = 1.0
    lambda_: float = Field(2.0, alias="lambda")
    mu: float = 0.1
    compute_budget_seconds: float = 3600.0


class OptimisationConfig(_Model):
    mixed_precision: Literal["auto", "off", "bf16", "fp16"] = "auto"
    gradient_checkpointing: bool = False
    gradient_accumulation: int = 1
    adaptive_batch: bool = True
    max_batch_size: int = 96
    dynamic_sampling: bool = True
    well_represented_loss: float = 0.35
    respot_check_fraction: float = 0.1
    max_grad_norm: float = 1.0


class ResourceConfig(_Model):
    max_memory_fraction: float = 0.85
    max_cpu_threads: int = 0
    max_gpu_memory_fraction: float = 0.9
    min_free_disk_gb: float = 1.0


class StatsConfig(_Model):
    engine: Literal["auto", "r", "python"] = "auto"
    rscript: str = "Rscript"


class DistributedConfig(_Model):
    backend: Literal["auto", "gloo", "nccl", "none"] = "auto"
    world_size: int = 1


class APIConfig(_Model):
    host: str = "127.0.0.1"
    port: int = 8470
    token_env: str = "GENII_CONTINUAL_TOKEN"


class Settings(_Model):
    workspace: str = "../workspace"
    seed: int = 20261223
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    sources: list[SourceConfig] = Field(default_factory=list)
    cycle: CycleConfig = Field(default_factory=CycleConfig)
    ingestion: IngestionConfig = Field(default_factory=IngestionConfig)
    embeddings: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    compression: CompressionConfig = Field(default_factory=CompressionConfig)
    synthesis: SynthesisConfig = Field(default_factory=SynthesisConfig)
    learning: LearningConfig = Field(default_factory=LearningConfig)
    synthetic: SyntheticConfig = Field(default_factory=SyntheticConfig)
    objective: ObjectiveConfig = Field(default_factory=ObjectiveConfig)
    optimisation: OptimisationConfig = Field(default_factory=OptimisationConfig)
    resources: ResourceConfig = Field(default_factory=ResourceConfig)
    stats: StatsConfig = Field(default_factory=StatsConfig)
    distributed: DistributedConfig = Field(default_factory=DistributedConfig)
    api: APIConfig = Field(default_factory=APIConfig)

    # Resolved at load time, not read from YAML.
    config_path: str | None = None

    @property
    def workspace_path(self) -> Path:
        return Path(self.workspace).expanduser().resolve()

    def path(self, *parts: str) -> Path:
        return self.workspace_path.joinpath(*parts)

    def expand(self, value: str) -> str:
        return value.replace("{workspace}", str(self.workspace_path))

    def config_hash(self) -> str:
        from .hashing import sha256_json

        payload = self.model_dump(mode="json", by_alias=True, exclude={"config_path"})
        return sha256_json(payload)[:16]


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _env_overrides(environ: dict[str, str]) -> dict[str, Any]:
    tree: dict[str, Any] = {}
    for key, raw in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        path = [p.lower() for p in key[len(ENV_PREFIX):].split("__") if p]
        if not path:
            continue
        node = tree
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = yaml.safe_load(raw)
    return tree


def load_settings(
    path: str | Path | None = None,
    overrides: dict[str, Any] | None = None,
    environ: dict[str, str] | None = None,
) -> Settings:
    """Load settings from YAML, then environment variables, then explicit overrides (highest precedence)."""
    environ = dict(os.environ if environ is None else environ)
    config_path = Path(path or environ.get("GENII_CONTINUAL_CONFIG") or DEFAULT_CONFIG_PATH).expanduser().resolve()
    data: dict[str, Any] = {}
    if config_path.exists():
        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    data = _deep_merge(data, _env_overrides(environ))
    if overrides:
        data = _deep_merge(data, overrides)
    if environ.get("GENII_CONTINUAL_HOME") and not (overrides and "workspace" in overrides):
        data["workspace"] = environ["GENII_CONTINUAL_HOME"]
    workspace = Path(str(data.get("workspace", "../workspace"))).expanduser()
    if not workspace.is_absolute():
        workspace = (config_path.parent / workspace).resolve()
    data["workspace"] = str(workspace)
    settings = Settings.model_validate(data)
    settings.config_path = str(config_path)
    settings.database.url = settings.expand(settings.database.url)
    for source in settings.sources:
        if source.path:
            expanded = settings.expand(source.path)
            p = Path(expanded).expanduser()
            if not p.is_absolute():
                p = (config_path.parent / p).resolve()
            source.path = str(p)
    return settings

"""Settings, read from config.yaml. Every limit the recursion obeys is here."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.yaml"


class Section(BaseModel):
    """A misspelt setting is an error, not silently ignored."""

    model_config = ConfigDict(extra="forbid")


class ModelSettings(Section):
    backend: Literal["openai", "transformers"] = "openai"
    # `openai`: any server with /v1/chat/completions (llama.cpp, vLLM, Ollama, a GENII server).
    base_url: str = "http://127.0.0.1:8080/v1"
    model: str = "genii-local"
    api_key_env: str | None = None
    # Sent with every request, for server-specific switches such as chat_template_kwargs.
    extra_body: dict = Field(default_factory=dict)
    # `transformers`: a folder or model name, and a GGUF file inside it if there is one.
    path: str | None = None
    gguf_file: str | None = None
    device: str = "auto"
    timeout_seconds: float = 300
    max_retries: int = 2


class ModelRoles(Section):
    """Which model plays which part. A critic or verifier with its own model errs differently from the generator."""

    generator: ModelSettings = Field(default_factory=ModelSettings)
    critic: ModelSettings | None = None
    verifier: ModelSettings | None = None


class BudgetSettings(Section):
    max_model_calls: int = Field(40, ge=1)
    max_tokens: int = Field(30_000, ge=1)
    max_seconds: float = Field(900, gt=0)
    max_tool_runs: int = Field(200, ge=0)


class RecursionSettings(Section):
    max_iterations: int = Field(4, ge=0)
    max_branches: int = Field(3, ge=1)
    max_depth: int = Field(2, ge=0)
    max_children: int = Field(5, ge=2)
    max_nodes: int = Field(12, ge=1)
    quality_threshold: float = Field(0.80, ge=0, le=1)
    min_improvement: float = Field(0.01, ge=0)
    patience: int = Field(2, ge=1)
    max_repeated_errors: int = Field(2, ge=1)
    prune_margin: float = Field(0.25, ge=0, le=1)
    max_answer_tokens: int = Field(700, ge=32)


class QualityWeights(Section):
    """w1..w5 of Q(S) = w1 A + w2 C + w3 V + w4 R + w5 K. They are normalised to sum to one."""

    accuracy: float = Field(0.40, ge=0)
    consistency: float = Field(0.15, ge=0)
    verification: float = Field(0.25, ge=0)
    completeness: float = Field(0.10, ge=0)
    knowledge: float = Field(0.10, ge=0)

    @model_validator(mode="after")
    def _normalise(self) -> QualityWeights:
        total = self.accuracy + self.consistency + self.verification + self.completeness + self.knowledge
        if total <= 0:
            raise ValueError("at least one quality weight must be positive")
        for name in type(self).model_fields:
            object.__setattr__(self, name, getattr(self, name) / total)
        return self


class SandboxSettings(Section):
    # `auto` picks bubblewrap, then docker. Without either, generated code is not run at all.
    backend: Literal["auto", "bubblewrap", "docker", "disabled"] = "auto"
    docker_image: str = "python:3.12-slim"
    timeout_seconds: float = 8
    memory_mb: int = 512
    max_processes: int = 32
    max_output_bytes: int = 64_000


class SchedulerSettings(Section):
    backend: Literal["asyncio", "ray", "broker"] = "asyncio"
    model_concurrency: int = Field(4, ge=1)
    cpu_concurrency: int = Field(4, ge=1)
    broker_address: str = "127.0.0.1:7461"
    broker_token_env: str = "GENII_BROKER_TOKEN"


class EmbeddingSettings(Section):
    # `hashing` needs no model. `openai` calls /v1/embeddings of a server.
    backend: Literal["hashing", "openai"] = "hashing"
    base_url: str = "http://127.0.0.1:8081/v1"
    model: str = "embedding"
    dimensions: int = 384


class MemorySettings(Section):
    enabled: bool = True
    # PostgreSQL with pgvector, or SQLite for one person on one computer.
    url: str = "sqlite:///~/.genii/recursive/memory.db"
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    min_similarity: float = Field(0.55, ge=0, le=1)
    max_results: int = Field(3, ge=0)


class MetaSettings(Section):
    learned_policy: bool = True
    # Probability of trying a strategy the policy does not prefer.
    exploration: float = Field(0.10, ge=0, le=1)
    min_observations: int = Field(20, ge=1)


class ApiSettings(Section):
    host: str = "127.0.0.1"
    port: int = 8430
    token_env: str = "GENII_RECURSIVE_TOKEN"
    max_concurrent_runs: int = Field(2, ge=1)
    keep_runs: int = Field(200, ge=1)


class Settings(Section):
    models: ModelRoles = Field(default_factory=ModelRoles)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    recursion: RecursionSettings = Field(default_factory=RecursionSettings)
    quality_weights: dict[str, QualityWeights] = Field(default_factory=lambda: {"default": QualityWeights()})
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    scheduler: SchedulerSettings = Field(default_factory=SchedulerSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    meta: MetaSettings = Field(default_factory=MetaSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    # Where the fitted correctness model, calibration and strategy policy are kept.
    state_dir: str = "~/.genii/recursive"

    def weights_for(self, domain: str) -> QualityWeights:
        return self.quality_weights.get(domain) or self.quality_weights.get("default") or QualityWeights()

    @property
    def state_path(self) -> Path:
        return Path(self.state_dir).expanduser()


def load_settings(path: str | Path | None = None) -> Settings:
    """Settings from `path`, else $GENII_RECURSIVE_CONFIG, else the config.yaml beside the code."""
    chosen = Path(path or os.environ.get("GENII_RECURSIVE_CONFIG") or DEFAULT_CONFIG).expanduser()
    if not chosen.exists():
        if path is None and chosen == DEFAULT_CONFIG:
            return Settings()
        raise FileNotFoundError(f"There is no configuration file at {chosen}")
    return Settings.model_validate(yaml.safe_load(chosen.read_text(encoding="utf-8")) or {})

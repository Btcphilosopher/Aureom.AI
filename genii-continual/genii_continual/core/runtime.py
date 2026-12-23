"""Runtime: the shared services every stage uses, built once from the settings."""

from __future__ import annotations

import os
from functools import cached_property
from typing import Any

from ..common.config import Settings, load_settings
from ..common.logging import get_logger
from ..infrastructure.checkpoint_manager import CheckpointManager
from ..infrastructure.database import Database
from ..infrastructure.embedding_models import Embedder, make_embedder
from ..infrastructure.object_store import ObjectStore, make_object_store
from ..infrastructure.stats_engine import StatsEngine, make_stats_engine

log = get_logger("runtime")


class Runtime:
    def __init__(self, settings: Settings | None = None, **overrides: Any) -> None:
        self.settings = settings or load_settings(overrides=overrides or None)
        self.settings.workspace_path.mkdir(parents=True, exist_ok=True)
        for source in self.settings.sources:
            if source.kind == "directory" and source.path and "inbox" in source.path:
                os.makedirs(source.path, exist_ok=True)
        if self.settings.resources.max_cpu_threads:
            import torch

            torch.set_num_threads(self.settings.resources.max_cpu_threads)

    @cached_property
    def db(self) -> Database:
        db = Database(self.settings.database.url, self.settings.database.echo)
        db.create_all()
        return db

    @cached_property
    def store(self) -> ObjectStore:
        return make_object_store(self.settings)

    @cached_property
    def stats(self) -> StatsEngine:
        return make_stats_engine(self.settings)

    @cached_property
    def embedder(self) -> Embedder:
        embedder = make_embedder(self.settings)
        key = f"memory/embedder/{embedder.name}.state"
        if self.store.exists(key):
            embedder.load_state_bytes(self.store.get(key))
        return embedder

    def save_embedder(self) -> None:
        state = self.embedder.state_bytes()
        if state:
            self.store.put(f"memory/embedder/{self.embedder.name}.state", state)

    @cached_property
    def checkpoints(self) -> CheckpointManager:
        return CheckpointManager(self.db, self.store)

    @cached_property
    def ontology(self):  # noqa: ANN201
        from ..synthesis.ontology import Ontology

        return Ontology(self.settings.synthesis.ontology, self.embedder)

    @cached_property
    def extractor(self):  # noqa: ANN201
        from ..synthesis.knowledge_extractor import KnowledgeExtractor

        return KnowledgeExtractor(self.ontology)

    @cached_property
    def kg(self):  # noqa: ANN201
        from ..memory.knowledge_graph import KnowledgeGraph, Neo4jMirror

        mirror = None
        cfg = self.settings.storage
        if cfg.graph_backend == "neo4j":
            password = os.environ.get(cfg.neo4j.password_env, "")
            mirror = Neo4jMirror(cfg.neo4j.uri, cfg.neo4j.user, password)
        return KnowledgeGraph(self.db, self.settings.synthesis.corroboration_sources,
                              self.settings.synthesis.numeric_tolerance, mirror)

    @cached_property
    def hypotheses(self):  # noqa: ANN201
        from ..synthesis.hypothesis_generator import HypothesisStore

        return HypothesisStore(self.db, self.kg, self.settings.synthesis.significance_alpha)

    @cached_property
    def procedural(self):  # noqa: ANN201
        from ..memory.memory_consolidation import ProceduralMemory

        return ProceduralMemory(self.db)

    @cached_property
    def vector_memory(self):  # noqa: ANN201
        from ..memory.vector_memory import make_vector_memory

        return make_vector_memory(self.settings, self.store, self.embedder.dim)

    @cached_property
    def semantic_memory(self):  # noqa: ANN201
        from ..memory.semantic_memory import SemanticMemory

        return SemanticMemory(self.db, self.store, self.kg, self.vector_memory, self.embedder)

    @cached_property
    def resources(self):  # noqa: ANN201
        from ..optimisation.resource_monitor import ResourceMonitor

        return ResourceMonitor(self.settings.resources, str(self.settings.workspace_path))

    def describe(self) -> dict[str, Any]:
        from ..common.native import native_info

        return {"workspace": str(self.settings.workspace_path), "database": self.db.dialect,
                "object_store": type(self.store).__name__, "stats_engine": self.stats.engine,
                "embedder": self.embedder.name, "native": native_info(),
                "vector_backend": self.settings.storage.vector_backend,
                "graph_backend": self.settings.storage.graph_backend, "config_hash": self.settings.config_hash()}

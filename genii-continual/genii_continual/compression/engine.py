"""The compression stage: apply every applicable mechanism to each new dataset version, measure each one, store the
artefacts, and choose the representation downstream learning should use."""

from __future__ import annotations

import io
import json
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ..common.config import Settings
from ..common.logging import get_logger
from ..common.text import sentences
from ..infrastructure.database import CompressionResultRow, Database, DatasetVersionRow
from ..infrastructure.object_store import ObjectStore
from ..synthesis.knowledge_extractor import KnowledgeExtractor
from .compression_metrics import CompressionEvaluation, downstream_retention, select_representation
from .knowledge_compression import compress_knowledge
from .lossless_compression import compress_table_lossless
from .neural_compression import evaluate_product_quantisation, train_neural_compressor
from .semantic_compression import semantic_compress
from .statistical_compression import numeric_matrix, statistical_compress

log = get_logger("compression")


@dataclass
class CompressionSummary:
    per_version: dict[str, dict[str, Any]] = field(default_factory=dict)
    concepts: list[dict[str, Any]] = field(default_factory=list)
    original_bytes: int = 0
    best_lossless_bytes: int = 0
    seconds: float = 0.0

    @property
    def ratio(self) -> float:
        return self.original_bytes / max(1, self.best_lossless_bytes)

    def to_dict(self) -> dict[str, Any]:
        return {"per_version": self.per_version, "concepts": len(self.concepts), "original_bytes": self.original_bytes,
                "best_lossless_bytes": self.best_lossless_bytes, "ratio": self.ratio, "seconds": self.seconds}


class CompressionEngine:
    def __init__(self, settings: Settings, db: Database, store: ObjectStore, embedder: Any,
                 extractor: KnowledgeExtractor, procedural: Any = None) -> None:
        self.settings = settings
        self.cfg = settings.compression
        self.db = db
        self.store = store
        self.embedder = embedder
        self.extractor = extractor
        self.procedural = procedural

    def _record(self, version: Any, evaluation: CompressionEvaluation, cycle_id: str | None,
                artifact_key: str | None = None) -> None:
        with self.db.session() as s:
            s.add(CompressionResultRow(
                version_id=version.version_id, method=evaluation.method, lossless=evaluation.lossless,
                original_bytes=evaluation.original_bytes, compressed_bytes=evaluation.compressed_bytes,
                ratio=evaluation.ratio, reconstruction_error=evaluation.reconstruction_error,
                semantic_retention=evaluation.semantic_retention, retrieval_accuracy=evaluation.retrieval_accuracy,
                downstream_score=evaluation.downstream_score, seconds=evaluation.seconds, artifact_key=artifact_key,
                details_json=json.loads(json.dumps(evaluation.details, default=str)), cycle_id=cycle_id))

    def compress_version(self, version: Any, cycle_id: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        table: pa.Table = version.table()
        evaluations: list[CompressionEvaluation] = []
        concepts: list[dict[str, Any]] = []
        report: dict[str, Any] = {"name": version.name, "records": table.num_rows}

        # 1. Lossless representations of the whole table (all verified by exact round trip)
        lossless = compress_table_lossless(table, self.cfg.lossless_codecs, self.cfg.zstd_level,
                                           self.cfg.train_zstd_dictionary)
        for r in lossless:
            evaluation = CompressionEvaluation(r.method, True, r.original_bytes, r.compressed_bytes, 0.0, 1.0, 1.0, 1.0,
                                               r.seconds, {**r.details, "verified": r.verified})
            if not r.verified:
                log.error("lossless method %s failed verification on %s", r.method, version.name)
                continue
            key = None
            if r.payload and r.method == "genii_columnar":
                key = self.store.put(f"compressed/{version.dataset_id}/{version.version_id}.gcc", r.payload)
            evaluations.append(evaluation)
            self._record(version, evaluation, cycle_id, key)
        best = min((e for e in evaluations if e.lossless), key=lambda e: e.compressed_bytes, default=None)
        report["lossless"] = {"best": best.method if best else None, "ratio": best.ratio if best else None,
                              "original_bytes": lossless[0].original_bytes if lossless else 0,
                              "best_bytes": best.compressed_bytes if best else 0}
        if self.procedural is not None and best is not None:
            self.procedural.record("codec", f"{version.modality}", {"method": best.method}, best.ratio)

        # 2. Semantic compression of text
        text_col = version.schema.text_column
        if text_col and self.cfg.semantic.enabled and table.num_rows >= 2:
            texts = [t or "" for t in table.column(text_col).to_pylist()]
            ids = table.column("_record_id").to_pylist()
            t0 = time.perf_counter()
            sem = semantic_compress(ids, texts, self.embedder, self.cfg.semantic.similarity_threshold,
                                    self.cfg.semantic.min_cluster_size, [version.dataset_id] * len(ids),
                                    self.cfg.zstd_level)
            payload = json.dumps(sem.to_payload(dict(zip(ids, texts))), ensure_ascii=False).encode()
            key = self.store.put(f"compressed/{version.dataset_id}/{version.version_id}.semantic.json", payload)
            evaluation = CompressionEvaluation("semantic", sem.lossless_verified, sem.original_bytes,
                                               sem.compressed_zstd_bytes, None, sem.semantic_retention,
                                               sem.retrieval_accuracy, None, time.perf_counter() - t0,
                                               {**sem.details, "gain_over_zstd": sem.gain_over_zstd,
                                                "redundancy": sem.redundancy, "structural_bytes": sem.structural_bytes})
            evaluations.append(evaluation)
            self._record(version, evaluation, cycle_id, key)
            report["semantic"] = {"concepts": len(sem.concepts), "redundancy": sem.redundancy,
                                  "gain_over_zstd": sem.gain_over_zstd, "retention": sem.semantic_retention,
                                  "retrieval": sem.retrieval_accuracy, "lossless": sem.lossless_verified}
            for c in sem.concepts:
                concepts.append({"concept_id": c.concept_id, "label": c.label, "keywords": c.keywords,
                                 "canonical_record_id": c.canonical_record_id, "canonical_text": c.canonical_text,
                                 "size": c.size, "dataset_id": version.dataset_id,
                                 "member_ids": [m.record_id for m in c.members],
                                 "exceptions": sorted({e for m in c.members for e in m.exceptions})[:20]})
            # 2b. Knowledge compression of the same text
            if self.cfg.knowledge.enabled:
                t0 = time.perf_counter()
                claims = []
                for text, rid in zip(texts, ids):
                    claims.extend(self.extractor.extract_text(text, rid, version.dataset_id, version.version_id))
                kc = compress_knowledge(claims, sem.original_bytes, sum(len(sentences(t)) for t in texts),
                                        self.cfg.knowledge.embedding_dim, self.cfg.knowledge.epochs, self.settings.seed)
                evaluation = CompressionEvaluation("knowledge_graph", False, kc.raw_bytes, max(1, kc.triple_bytes),
                                                   None, kc.sentence_coverage, kc.hits_at_1, None,
                                                   time.perf_counter() - t0,
                                                   {"triples": kc.triples, "entities": kc.entities,
                                                    "relations": kc.relations, "embedding_bytes": kc.embedding_bytes,
                                                    "hits_at_10": kc.hits_at_10, "mrr": kc.mrr})
                evaluations.append(evaluation)
                self._record(version, evaluation, cycle_id)
                report["knowledge"] = {"triples": kc.triples, "coverage": kc.sentence_coverage,
                                       "hits_at_1": kc.hits_at_1, "structural_ratio": kc.structural_ratio}
            # 2c. Product quantisation of the record embeddings (vector memory representation)
            if table.num_rows >= 64:
                emb = self.embedder.encode(texts)
                pq_eval = evaluate_product_quantisation(emb, self.cfg.product_quantisation.subspaces,
                                                        self.cfg.product_quantisation.centroids, self.settings.seed)
                if pq_eval:
                    evaluation = CompressionEvaluation("product_quantisation", False, pq_eval["original_bytes"],
                                                       pq_eval["compressed_bytes"], pq_eval["relative_rmse"], None,
                                                       pq_eval["recall_at_10"], None, 0.0, pq_eval)
                    evaluations.append(evaluation)
                    self._record(version, evaluation, cycle_id)
                    report["product_quantisation"] = pq_eval

        # 3. Statistical compression of numeric columns
        if self.cfg.statistical.enabled and not text_col:
            t0 = time.perf_counter()
            stat = statistical_compress(table, version.schema, self.cfg.statistical.pca_variance,
                                        self.cfg.statistical.redundancy_correlation, self.cfg.statistical.sparse_atoms,
                                        self.cfg.statistical.max_rows, self.cfg.statistical.backend, self.settings.seed)
            if stat is not None:
                downstream = self._downstream(table, version) if len(stat.columns) >= 3 else None
                evaluation = CompressionEvaluation(
                    "statistical", False, stat.original_bytes, stat.compressed_bytes, stat.reconstruction_error, None,
                    None, downstream["retention"] if downstream else None, time.perf_counter() - t0,
                    {"pca": stat.pca, "redundant": stat.redundant, "constant": stat.constant_columns,
                     "distribution_groups": stat.distribution_groups, "intrinsic_dimension": stat.intrinsic_dimension,
                     "sparse_coding": stat.sparse_coding, "temporal": stat.temporal, "downstream": downstream,
                     "correlations": stat.correlations[:50]})
                key = self.store.put(f"compressed/{version.dataset_id}/{version.version_id}.statistical.json",
                                     json.dumps(stat.to_dict(), default=str).encode())
                evaluations.append(evaluation)
                self._record(version, evaluation, cycle_id, key)
                report["statistical"] = {"pca_components": stat.pca.get("components"), "columns": len(stat.columns),
                                         "redundant": len(stat.redundant), "ratio": stat.ratio,
                                         "reconstruction_error": stat.reconstruction_error,
                                         "intrinsic_dimension": stat.intrinsic_dimension,
                                         "temporal_series": len(stat.temporal.get("series", []))}

        # 4. Neural compression of the numeric matrix (or thumbnails for images)
        if self.cfg.neural.enabled and not text_col:
            matrix = self._neural_input(table, version)
            if matrix is not None and matrix.shape[0] >= 32 and matrix.shape[1] >= 3:
                t0 = time.perf_counter()
                neural = train_neural_compressor(matrix, self.cfg.neural.kind, self.cfg.neural.latent_dim,
                                                 self.cfg.neural.epochs, self.cfg.neural.codebook_size,
                                                 self.settings.seed)
                key = self.store.put(f"compressed/{version.dataset_id}/{version.version_id}.{neural.kind}.pt",
                                     neural.model_state)
                evaluation = CompressionEvaluation(
                    f"neural_{neural.kind}", False, neural.original_bytes, neural.compressed_bytes + neural.decoder_bytes,
                    neural.relative_rmse, None, neural.retrieval_recall_at_10, None, time.perf_counter() - t0,
                    {"latent": neural.latent, "code_bytes": neural.compressed_bytes,
                     "decoder_bytes": neural.decoder_bytes, "final_loss": neural.losses[-1], **neural.details})
                evaluations.append(evaluation)
                self._record(version, evaluation, cycle_id, key)
                report["neural"] = {"kind": neural.kind, "ratio": neural.ratio, "relative_rmse": neural.relative_rmse,
                                    "recall_at_10": neural.retrieval_recall_at_10}

        report["selection"] = select_representation(evaluations, min_retention=0.9)
        report["evaluations"] = [e.to_dict() for e in evaluations]
        with self.db.session() as s:
            row = s.get(DatasetVersionRow, version.version_id)
            if row is not None:
                row.status = "compressed"
                row.metadata_json = {**row.metadata_json, "representation": report["selection"]}
        return report, concepts

    def _neural_input(self, table: pa.Table, version: Any) -> np.ndarray | None:
        if "thumbnail" in table.column_names:
            values = table.column("thumbnail").to_pylist()
            width = max((len(v) for v in values if v), default=0)
            if width:
                return np.array([v if v and len(v) == width else [0.0] * width for v in values], dtype=np.float32)
        matrix, names, _ = numeric_matrix(table, version.schema, self.cfg.statistical.max_rows)
        return matrix if matrix.size else None

    def _downstream(self, table: pa.Table, version: Any) -> dict[str, float] | None:
        """Does the PCA representation keep what a model needs to predict one column from the others?"""
        matrix, names, _ = numeric_matrix(table, version.schema, 20_000)
        if matrix.shape[1] < 3:
            return None
        finite_rows = np.all(np.isfinite(matrix), axis=1)
        matrix = matrix[finite_rows]
        target, features = matrix[:, -1], matrix[:, :-1]
        if len(target) < 30 or np.std(target) == 0:
            return None
        mean, std = features.mean(axis=0), features.std(axis=0)
        std[std == 0] = 1.0
        z = (features - mean) / std
        u, s, vt = np.linalg.svd(z, full_matrices=False)
        k = int(np.searchsorted(np.cumsum(s ** 2) / np.sum(s ** 2), self.cfg.statistical.pca_variance) + 1)
        compressed = (u[:, :k] * s[:k]) @ vt[:k]
        return downstream_retention(z, compressed, target, "regression", self.settings.seed)

    def run(self, versions: list[Any], cycle_id: str | None = None, done: set[str] | None = None,
            on_unit: Any = None) -> CompressionSummary:
        summary = CompressionSummary()
        t0 = time.perf_counter()
        for version in versions:
            if done and version.version_id in done:
                continue
            try:
                report, concepts = self.compress_version(version, cycle_id)
            except Exception as exc:  # noqa: BLE001
                log.exception("compression failed for %s", version.name)
                report, concepts = {"name": version.name, "error": str(exc)}, []
            summary.per_version[version.version_id] = report
            summary.concepts.extend(concepts)
            ll = report.get("lossless", {})
            summary.original_bytes += ll.get("original_bytes", 0) or 0
            summary.best_lossless_bytes += ll.get("best_bytes", 0) or 0
            if on_unit:
                on_unit(version.version_id, report)
        summary.seconds = time.perf_counter() - t0
        return summary


def load_concepts(store: ObjectStore, versions: list[Any]) -> list[dict[str, Any]]:
    """Concepts of earlier compression runs, read back from the stored semantic payloads."""
    out = []
    for v in versions:
        key = f"compressed/{v.dataset_id}/{v.version_id}.semantic.json"
        if not store.exists(key):
            continue
        payload = json.loads(store.get(key))
        for c in payload["concepts"]:
            out.append({"concept_id": c["concept_id"], "label": c["label"], "keywords": c["keywords"],
                        "canonical_record_id": c["canonical_record_id"], "canonical_text": c["canonical_text"],
                        "size": 1 + len(c["members"]), "dataset_id": v.dataset_id,
                        "member_ids": [m["record_id"] for m in c["members"]],
                        "exceptions": sorted({e for m in c["members"] for e in m["exceptions"]})[:20]})
    return out



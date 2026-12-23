"""Knowledge synthesis: turn the datasets that arrived this cycle into structured, attributed knowledge and merge it
into the unified graph.

For every new dataset version: extract claims (text patterns or table rows), resolve entities against each other
and against the graph, align attribute names, write entities, relationships and attribute claims with evidence
(agreements reinforce, disagreements are kept as contested), discover statistical relationships in the numeric
data, re-test open hypotheses on the new records, and generate new hypotheses. After all versions: compare shared
attributes across datasets, find knowledge gaps, and update node importance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from ..common.logging import get_logger
from ..common.text import normalise_name
from ..compression.statistical_compression import numeric_matrix
from ..memory.knowledge_graph import KnowledgeGraph, Status
from .entity_resolution import EntityResolver
from .hypothesis_generator import (
    HypothesisStore,
    from_association,
    from_granger,
    knowledge_gaps,
)
from .knowledge_extractor import Claim, KnowledgeExtractor
from .relationship_discovery import (
    compare_shared_attributes,
    correlations,
    granger_relationships,
    mutual_information,
)

log = get_logger("synthesis")


@dataclass
class SynthesisResult:
    claims: int = 0
    claims_by_source: dict[str, int] = field(default_factory=dict)
    nodes_created: int = 0
    edges_created: int = 0
    reinforced: int = 0
    contested: int = 0
    entity_merges: list[dict[str, Any]] = field(default_factory=list)
    statistical_relationships: list[dict[str, Any]] = field(default_factory=list)
    hypotheses_created: list[dict[str, Any]] = field(default_factory=list)
    hypotheses_resolved: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    cross_dataset: list[dict[str, Any]] = field(default_factory=list)
    concepts_linked: int = 0
    per_dataset: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


class KnowledgeSynthesiser:
    def __init__(self, kg: KnowledgeGraph, extractor: KnowledgeExtractor, resolver: EntityResolver,
                 hypotheses: HypothesisStore, correlation_min: float = 0.6, mi_min: float = 0.25,
                 alpha: float = 0.01, granger_max_lag: int = 4, max_relationships: int = 40) -> None:
        self.kg = kg
        self.max_relationships = max_relationships
        self.extractor = extractor
        self.resolver = resolver
        self.hypotheses = hypotheses
        self.correlation_min = correlation_min
        self.mi_min = mi_min
        self.alpha = alpha
        self.granger_max_lag = granger_max_lag

    # -------------------------------------------------------------------------------------- claims
    def extract(self, version: Any) -> list[Claim]:
        table: pa.Table = version.new_rows()
        if table.num_rows == 0:
            return []
        if version.schema.text_column:
            claims: list[Claim] = []
            texts = table.column(version.schema.text_column).to_pylist()
            ids = table.column("_record_id").to_pylist()
            for text, rid in zip(texts, ids):
                if text:
                    claims.extend(self.extractor.extract_text(text, rid, version.dataset_id, version.version_id))
            return claims
        return self.extractor.extract_table(table, version.schema, version.dataset_id, version.version_id)

    def write_claims(self, claims: list[Claim], version: Any, result: SynthesisResult, cycle_id: str | None) -> None:
        if not claims:
            return
        mentions = [c.subject for c in claims] + [c.object for c in claims if c.object_kind == "entity"]
        with self.kg.db.session() as s:
            from sqlalchemy import select

            from ..infrastructure.database import KGNodeRow

            known = [r for (r,) in s.execute(select(KGNodeRow.label)).all()]
        resolution = self.resolver.resolve(mentions, known=known)
        result.entity_merges.extend(resolution.merges[:50])
        concept_for_subject = version.domain or "entity"
        with self.kg.batch():
            for claim in claims:
                subject = resolution.canonical.get(claim.subject.strip(), claim.subject)
                source = {"dataset_id": version.dataset_id, "version_id": version.version_id,
                          "record_id": claim.record_id, "uri": version.uri}
                node_id, created = self.kg.upsert_node(subject, concept=concept_for_subject, dataset_id=version.dataset_id,
                                                       source=source, confidence=claim.confidence, cycle_id=cycle_id,
                                                       attributes={"dataset_group": version.domain})
                if normalise_name(claim.subject) != normalise_name(subject):
                    self.kg.add_alias(node_id, claim.subject)
                result.nodes_created += int(created)
                evidence = {"kind": "table_row" if claim.source == "table" else "text_extraction",
                            "dataset_id": version.dataset_id, "version_id": version.version_id,
                            "record_id": claim.record_id, "statement": claim.statement, "source": source,
                            "stats": {"pattern": claim.pattern, "confidence": claim.confidence}}
                if claim.object_kind == "entity":
                    obj = resolution.canonical.get(claim.object.strip(), claim.object)
                    concept = "class" if claim.relation == "is_a" else "entity"
                    obj_id, obj_created = self.kg.upsert_node(obj, concept=concept, dataset_id=version.dataset_id,
                                                              source=source, confidence=claim.confidence,
                                                              cycle_id=cycle_id)
                    result.nodes_created += int(obj_created)
                    _, outcome = self.kg.upsert_edge(node_id, obj_id, claim.relation, Status.SOURCE_ASSERTED,
                                                     claim.confidence, polarity=claim.polarity, evidence=evidence,
                                                     cycle_id=cycle_id)
                    result.edges_created += int(outcome == "created")
                else:
                    if not claim.polarity:
                        continue  # a negated attribute value states what something is not; kept only as evidence text
                    outcome = self.kg.add_claim(node_id, claim.relation, claim.object, claim.value_num, claim.unit,
                                                version.dataset_id, evidence, claim.origin, cycle_id)["outcome"]
                result.reinforced += int(outcome == "reinforced")
                result.contested += int(outcome == "contested")

    # -------------------------------------------------------------------------------------- statistics
    def discover_relationships(self, version: Any, result: SynthesisResult, cycle_id: str | None) -> None:
        table: pa.Table = version.table()
        schema = version.schema
        if schema.text_column or table.num_rows < 20:
            return
        matrix, names, _ = numeric_matrix(table, schema, max_rows=50_000)
        if matrix.shape[1] < 2:
            return
        ordered = bool(schema.timestamp_column) or version.modality in {"audio", "video", "scientific"}
        if schema.timestamp_column and schema.timestamp_column in table.column_names:
            try:
                key = table.column(schema.timestamp_column)
                if pa.types.is_string(key.type):
                    key = pc.strptime(key, "%Y-%m-%dT%H:%M:%S", "s", error_is_null=True)
                order = np.argsort(np.asarray(pc.cast(key, pa.int64()).to_numpy(zero_copy_only=False)), kind="stable")
                matrix = matrix[order] if len(order) == len(matrix) else matrix
            except (pa.ArrowInvalid, pa.ArrowNotImplementedError, TypeError, ValueError):
                pass
        aligned = {n: self.extractor.ontology.align(n).canonical for n in names}
        labels = {n: f"{aligned[n].replace('_', ' ')} ({version.name})" for n in names}

        # Re-test open hypotheses on the new records only.
        if version.n_new_records < version.n_records and version.n_new_records >= 30:
            new_table = version.new_rows()
            new_matrix, new_names, _ = numeric_matrix(new_table, schema)
            series = {n: new_matrix[:, i] for i, n in enumerate(new_names)}
            result.hypotheses_resolved.extend(
                self.hypotheses.verify_with_series(series, version.dataset_id, version.version_id, cycle_id))

        variable_nodes: dict[str, str] = {}

        def variable(name: str) -> str:
            if name not in variable_nodes:
                node_id, created = self.kg.upsert_node(labels[name], concept="variable", dataset_id=version.dataset_id,
                                                       cycle_id=cycle_id, attributes={"column": name,
                                                                                      "attribute": aligned[name],
                                                                                      "dataset": version.name})
                variable_nodes[name] = node_id
                result.nodes_created += int(created)
            return variable_nodes[name]

        corr = correlations(matrix, names, self.alpha, min_abs=0.3)
        if len(corr) > self.max_relationships:
            # Wide tables (spectra, embeddings) correlate almost everywhere; keep the strongest associations so the
            # graph records structure rather than every pair.
            corr = sorted(corr, key=lambda r: -abs(r.strength))[: self.max_relationships]
        categorical = {f.name: np.asarray(table.column(f.name).to_pylist(), dtype=object).astype(str)
                       for f in schema.fields if f.semantic_type == "categorical" and f.name in table.column_names
                       and not f.name.startswith("_")}
        mi_input = {**{n: matrix[:, i] for i, n in enumerate(names)}, **categorical} if categorical else {}
        mi = mutual_information(mi_input, self.alpha, self.mi_min) if len(categorical) and len(mi_input) > 1 else []
        granger = granger_relationships({n: matrix[:, i] for i, n in enumerate(names)}, self.granger_max_lag,
                                        self.alpha) if ordered and len(matrix) >= 30 and len(names) <= 16 else []
        granger = sorted(granger, key=lambda r: r.p_value)[: self.max_relationships]
        granger_pairs = {frozenset((g.a, g.b)) for g in granger}
        with self.kg.batch():
            for rel in corr + mi:
                for side in (rel.a, rel.b):
                    if side in categorical and side not in labels:
                        labels[side] = f"{side} ({version.name})"
                        aligned[side] = side
                a, b = variable(rel.a), variable(rel.b)
                evidence = {"kind": "statistical_test", "dataset_id": version.dataset_id,
                            "version_id": version.version_id, "statement": f"{rel.kind} between {rel.a} and {rel.b}",
                            "stats": {"strength": rel.strength, "p_value": rel.p_value, "q_value": rel.q_value,
                                      "n": rel.n, **rel.details}}
                _, outcome = self.kg.upsert_edge(a, b, "statistically_associated_with", Status.STATISTICAL,
                                                 min(0.99, abs(rel.strength)), rel.strength, rel.p_value,
                                                 evidence=evidence, cycle_id=cycle_id)
                result.edges_created += int(outcome == "created")
                result.statistical_relationships.append({"dataset": version.name, "a": rel.a, "b": rel.b,
                                                         "kind": rel.kind, "strength": rel.strength,
                                                         "p_value": rel.p_value, "q_value": rel.q_value, "n": rel.n})
                if (rel.kind == "correlation" and abs(rel.strength) >= self.correlation_min
                        and frozenset((rel.a, rel.b)) not in granger_pairs):
                    hyp = from_association(rel, version.dataset_id, labels)
                    if self.hypotheses.add(hyp, cycle_id):
                        result.hypotheses_created.append({"id": hyp.id, "kind": hyp.kind, "statement": hyp.statement})
            for rel in granger:
                a, b = variable(rel.a), variable(rel.b)
                edge_id, outcome = self.kg.upsert_edge(
                    a, b, "may_cause", Status.HYPOTHESIS, 0.3, rel.strength, rel.p_value,
                    evidence={"kind": "statistical_test", "dataset_id": version.dataset_id,
                              "version_id": version.version_id, "statement": f"Granger: {rel.a} -> {rel.b}",
                              "stats": {"p_value": rel.p_value, "q_value": rel.q_value, **rel.details}},
                    cycle_id=cycle_id)
                result.edges_created += int(outcome == "created")
                hyp = from_granger(rel, version.dataset_id, labels)
                hyp.edge_id = edge_id
                if self.hypotheses.add(hyp, cycle_id):
                    result.hypotheses_created.append({"id": hyp.id, "kind": hyp.kind, "statement": hyp.statement})
                result.statistical_relationships.append({"dataset": version.name, "a": rel.a, "b": rel.b,
                                                         "kind": "granger", "strength": rel.strength,
                                                         "p_value": rel.p_value, "lag": rel.details.get("lag")})

    # -------------------------------------------------------------------------------------- concepts
    def link_concepts(self, concepts: list[dict[str, Any]], claims_by_record: dict[str, list[Claim]],
                      result: SynthesisResult, cycle_id: str | None) -> None:
        with self.kg.batch():
            for concept in concepts:
                if concept.get("size", 1) < 2:
                    continue
                node_id, created = self.kg.upsert_node(
                    f"concept: {concept['label']}", concept="concept", description=concept["canonical_text"][:500],
                    dataset_id=concept.get("dataset_id"), cycle_id=cycle_id,
                    attributes={"concept_id": concept["concept_id"], "members": concept.get("size"),
                                "keywords": concept.get("keywords", [])})
                result.nodes_created += int(created)
                for claim in claims_by_record.get(concept["canonical_record_id"], []):
                    target = self.kg.resolve(claim.subject)
                    if target:
                        self.kg.upsert_edge(node_id, target, "describes", Status.SOURCE_ASSERTED, 0.6,
                                            evidence={"kind": "text_extraction", "dataset_id": concept.get("dataset_id"),
                                                      "record_id": concept["canonical_record_id"],
                                                      "statement": concept["canonical_text"][:300]}, cycle_id=cycle_id)
                        result.concepts_linked += 1

    # -------------------------------------------------------------------------------------- run
    def run(self, versions: list[Any], concepts: list[dict[str, Any]] | None = None,
            cycle_id: str | None = None) -> SynthesisResult:
        result = SynthesisResult()
        claims_by_record: dict[str, list[Claim]] = {}
        for version in versions:
            claims = self.extract(version)
            for c in claims:
                if c.record_id:
                    claims_by_record.setdefault(c.record_id, []).append(c)
            before = (result.nodes_created, result.edges_created, result.contested)
            self.write_claims(claims, version, result, cycle_id)
            result.claims += len(claims)
            for c in claims:
                result.claims_by_source[c.source] = result.claims_by_source.get(c.source, 0) + 1
            try:
                self.discover_relationships(version, result, cycle_id)
            except Exception as exc:  # noqa: BLE001 - statistics on one dataset must not stop synthesis
                log.warning("relationship discovery failed for %s: %s", version.name, exc)
            result.per_dataset[version.dataset_id] = {
                "name": version.name, "claims": len(claims), "nodes_created": result.nodes_created - before[0],
                "edges_created": result.edges_created - before[1], "contested": result.contested - before[2]}
        if concepts:
            self.link_concepts(concepts, claims_by_record, result, cycle_id)
        # Cross-dataset comparison of shared attributes
        facts = self.kg.db
        values: dict[str, dict[str, list[tuple[str, float]]]] = {}
        from sqlalchemy import select

        from ..infrastructure.database import KGClaimRow

        with facts.session() as s:
            for c in s.execute(select(KGClaimRow).where(KGClaimRow.origin == "original")).scalars():
                if c.canonical_value is None:
                    continue
                for ds in c.dataset_ids_json:
                    values.setdefault(c.attribute, {}).setdefault(ds, []).append((c.node_id, c.canonical_value))
        result.cross_dataset = compare_shared_attributes(values, self.kg.numeric_tolerance)
        result.hypotheses_resolved.extend(self.hypotheses.verify_gaps(cycle_id))
        for gap in knowledge_gaps(self.kg.db):
            if self.hypotheses.add(gap, cycle_id):
                result.gaps.append({"id": gap.id, "statement": gap.statement, "test": gap.test})
        self.kg.update_importance()
        return result
